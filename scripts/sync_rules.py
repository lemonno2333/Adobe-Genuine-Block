#!/usr/bin/env python3
"""Sync Adobe-Block-Hosts-List upstream hosts into a Clash/Stash domain rule-provider YAML."""

from __future__ import annotations

import argparse
import ipaddress
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.request

DEFAULT_UPSTREAM_URL = (
    "https://raw.githubusercontent.com/ethanaicode/Adobe-Block-Hosts-List/main/hosts"
)
UPSTREAM_REPO_URL = "https://github.com/ethanaicode/Adobe-Block-Hosts-List"

IGNORED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "local",
        "broadcasthost",
        "ip6-localhost",
        "ip6-loopback",
        "ip6-localnet",
        "ip6-mcastprefix",
        "ip6-allnodes",
        "ip6-allrouters",
        "ip6-allhosts",
    }
)

DOMAIN_LABEL_RE = re.compile(r"^[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?$")

REPO_ROOT = Path(__file__).resolve().parent.parent


def is_valid_domain(domain: str) -> bool:
    """Return True if domain is a valid multi-label DNS name."""
    if not domain or len(domain) > 253 or "." not in domain:
        return False
    if domain.startswith(".") or domain.endswith("."):
        return False
    labels = domain.split(".")
    if any(not DOMAIN_LABEL_RE.match(label) for label in labels):
        return False
    if all(label.isdigit() for label in labels):
        return False
    return True


def is_covered_by_wildcard(domain: str, wildcard_set: set[str]) -> bool:
    """Return True if domain matches a wildcard suffix (itself or any parent domain)."""
    if domain in wildcard_set:
        return True
    parts = domain.split(".")
    for i in range(1, len(parts) - 1):
        if ".".join(parts[i:]) in wildcard_set:
            return True
    return False


def load_wildcards(path: Path) -> list[str]:
    """Load, normalize, validate, deduplicate, and prune wildcard suffixes from file."""
    content = path.read_text(encoding="utf-8")
    normalized: list[str] = []
    seen: set[str] = set()

    for lineno, raw_line in enumerate(content.splitlines(), 1):
        entry = raw_line.split("#", 1)[0].strip().lower()
        if not entry:
            continue
        if entry.startswith("+."):
            entry = entry[2:]
        elif entry.startswith("."):
            entry = entry[1:]
        entry = entry.rstrip(".")

        if not is_valid_domain(entry):
            raise ValueError(f"Invalid wildcard entry on line {lineno} in {path}: {raw_line!r}")

        if entry not in seen:
            seen.add(entry)
            normalized.append(entry)

    all_wildcards = set(normalized)
    return [
        wildcard
        for wildcard in normalized
        if not is_covered_by_wildcard(wildcard, all_wildcards - {wildcard})
    ]


def load_excludes(path: Path) -> tuple[set[str], set[str]]:
    """Load exact and suffix domain exclusions from file."""
    content = path.read_text(encoding="utf-8")
    exact_excludes: set[str] = set()
    suffix_excludes: set[str] = set()

    for lineno, raw_line in enumerate(content.splitlines(), 1):
        entry = raw_line.split("#", 1)[0].strip().lower()
        if not entry:
            continue

        is_suffix = False
        if entry.startswith("+."):
            entry = entry[2:]
            is_suffix = True
        elif entry.startswith("."):
            entry = entry[1:]
            is_suffix = True
        entry = entry.rstrip(".")

        if not is_valid_domain(entry):
            raise ValueError(f"Invalid exclude entry on line {lineno} in {path}: {raw_line!r}")

        if is_suffix:
            suffix_excludes.add(entry)
        else:
            exact_excludes.add(entry)

    return exact_excludes, suffix_excludes


def is_excluded(domain: str, exact_excludes: set[str], suffix_excludes: set[str]) -> bool:
    """Return True if domain matches an exact or suffix exclusion rule."""
    return domain in exact_excludes or is_covered_by_wildcard(domain, suffix_excludes)


def fetch_hosts(url: str, timeout: float = 30.0, retries: int = 3) -> str:
    """Download the upstream hosts file with retry and exponential backoff."""
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Adobe-Genuine-Block-Sync/1.0"},
    )
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError) as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(2 ** (attempt - 1))
    assert last_error is not None
    raise last_error


def parse_hosts(text: str) -> tuple[set[str], int, list[str]]:
    """Parse hosts-format text into domain names, ignored IP/CIDR count, and warnings."""
    domains: set[str] = set()
    ignored_ip_count = 0
    warnings: list[str] = []

    for lineno, raw_line in enumerate(text.splitlines(), 1):
        cleaned = raw_line.split("#", 1)[0].strip()
        if not cleaned:
            continue
        parts = cleaned.split()
        if len(parts) < 2:
            warnings.append(f"Line {lineno}: expected '<ip> <host...>', got {raw_line!r}")
            continue

        try:
            ipaddress.ip_address(parts[0])
        except ValueError:
            warnings.append(f"Line {lineno}: invalid leading IP {parts[0]!r}")
            continue

        for raw_token in parts[1:]:
            tok = raw_token.strip().lower().rstrip(".")
            if not tok or tok in IGNORED_HOSTNAMES:
                continue

            try:
                addr = ipaddress.ip_address(tok)
            except ValueError:
                if "/" in tok:
                    try:
                        net = ipaddress.ip_network(tok, strict=False)
                    except ValueError:
                        warnings.append(f"Line {lineno}: invalid CIDR/host token {raw_token!r}")
                        continue
                    if net.is_unspecified or net.is_loopback:
                        continue
                    ignored_ip_count += 1
                elif is_valid_domain(tok):
                    domains.add(tok)
                else:
                    warnings.append(f"Line {lineno}: invalid host token {raw_token!r}")
                continue

            if addr.is_unspecified or addr.is_loopback:
                continue
            ignored_ip_count += 1

    return domains, ignored_ip_count, warnings


def build_domain_payload(
    domains: set[str],
    wildcards: list[str],
    exact_excludes: set[str] | None = None,
    suffix_excludes: set[str] | None = None,
) -> tuple[list[str], int, int, list[str]]:
    """Build ordered domain rule payload with exclusions and active-wildcard conflict warnings."""
    exact_ex = exact_excludes or set()
    suffix_ex = suffix_excludes or set()

    active_wildcards = [w for w in wildcards if not is_excluded(w, exact_ex, suffix_ex)]
    active_wildcard_set = set(active_wildcards)

    conflict_warnings: list[str] = []
    for ex in sorted(exact_ex | suffix_ex):
        if is_covered_by_wildcard(ex, active_wildcard_set):
            conflict_warnings.append(
                f"Excluded entry {ex!r} is still covered by an active wildcard in wildcards.txt"
            )

    excluded_domains = {d for d in domains if is_excluded(d, exact_ex, suffix_ex)}
    kept_domains = domains - excluded_domains
    exact_domains = sorted(
        domain for domain in kept_domains if not is_covered_by_wildcard(domain, active_wildcard_set)
    )
    payload = [f"+.{wildcard}" for wildcard in active_wildcards] + exact_domains
    return payload, len(exact_domains), len(excluded_domains), conflict_warnings


def render_yaml(payload: list[str], behavior: str) -> str:
    """Render deterministic Clash/Stash rule-provider YAML without timestamps."""
    lines = [
        f"# Source: {UPSTREAM_REPO_URL}",
        f"# Behavior: {behavior}",
    ]
    if not payload:
        lines.append("payload: []")
    else:
        lines.append("payload:")
        for item in payload:
            if any(ch in item for ch in ("'", "\n", "\r")):
                raise ValueError(f"Unsafe character in YAML payload entry: {item!r}")
            lines.append(f"  - '{item}'")
    return "\n".join(lines) + "\n"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sync upstream Adobe block hosts into a Clash/Stash domain rule-provider YAML."
    )
    parser.add_argument(
        "--url",
        default=DEFAULT_UPSTREAM_URL,
        help="Upstream hosts URL (default: %(default)s)",
    )
    parser.add_argument(
        "--input",
        help="Optional local hosts file path (or '-' for stdin) instead of fetching --url",
    )
    parser.add_argument(
        "--wildcards",
        type=Path,
        default=REPO_ROOT / "wildcards.txt",
        help="Path to wildcard domain suffixes file (default: %(default)s)",
    )
    parser.add_argument(
        "--excludes",
        type=Path,
        default=REPO_ROOT / "excludes.txt",
        help="Path to excluded domains file (default: %(default)s)",
    )
    parser.add_argument(
        "--domain-out",
        type=Path,
        default=REPO_ROOT / "Adobe-Genuine-Block.yaml",
        help="Output path for domain rule-provider YAML (default: %(default)s)",
    )
    parser.add_argument(
        "--min-domains",
        type=int,
        default=50,
        help="Minimum parsed unique upstream domains required to update outputs (default: %(default)s)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    try:
        wildcards = load_wildcards(args.wildcards)
    except (OSError, ValueError) as exc:
        print(f"Error loading wildcards from {args.wildcards}: {exc}", file=sys.stderr)
        return 1

    try:
        exact_excludes, suffix_excludes = load_excludes(args.excludes)
    except (OSError, ValueError) as exc:
        print(f"Error loading excludes from {args.excludes}: {exc}", file=sys.stderr)
        return 1

    try:
        if args.input is not None:
            if args.input == "-":
                hosts_text = sys.stdin.read()
            else:
                hosts_text = Path(args.input).read_text(encoding="utf-8", errors="replace")
        else:
            hosts_text = fetch_hosts(args.url)
    except (OSError, urllib.error.URLError, TimeoutError) as exc:
        print(f"Error reading upstream hosts: {exc}", file=sys.stderr)
        return 1

    domains, ignored_ip_count, warnings = parse_hosts(hosts_text)
    for warning in warnings:
        print(f"Warning: {warning}", file=sys.stderr)

    if len(domains) < args.min_domains:
        print(
            f"Error: parsed only {len(domains)} unique domains (< --min-domains={args.min_domains}); "
            "refusing to overwrite output files.",
            file=sys.stderr,
        )
        return 1

    domain_payload, exact_count, excluded_count, conflict_warnings = build_domain_payload(
        domains,
        wildcards,
        exact_excludes,
        suffix_excludes,
    )
    for warning in conflict_warnings:
        print(f"Warning: {warning}", file=sys.stderr)

    domain_yaml = render_yaml(domain_payload, behavior="domain")

    args.domain_out.parent.mkdir(parents=True, exist_ok=True)
    args.domain_out.write_text(domain_yaml, encoding="utf-8", newline="\n")

    active_wildcard_count = len(domain_payload) - exact_count
    print(
        f"Synced {len(domains)} upstream domains (excluded {excluded_count}, ignored {ignored_ip_count} IPs) "
        f"-> {len(domain_payload)} rules ({active_wildcard_count} wildcards + {exact_count} exact) "
        f"-> {args.domain_out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
