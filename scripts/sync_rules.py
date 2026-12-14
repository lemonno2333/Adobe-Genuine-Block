#!/usr/bin/env python3
"""Sync Adobe-Block-Hosts-List upstream hosts into Clash/Stash rule-provider YAMLs."""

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


def parse_hosts(
    text: str,
) -> tuple[
    set[str],
    set[ipaddress.IPv4Network],
    set[ipaddress.IPv6Network],
    list[str],
]:
    """Parse hosts-format text into domain names, IPv4 networks, IPv6 networks, and warnings."""
    domains: set[str] = set()
    ipv4_nets: set[ipaddress.IPv4Network] = set()
    ipv6_nets: set[ipaddress.IPv6Network] = set()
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
                    if isinstance(net, ipaddress.IPv4Network):
                        ipv4_nets.add(net)
                    else:
                        ipv6_nets.add(net)
                elif is_valid_domain(tok):
                    domains.add(tok)
                else:
                    warnings.append(f"Line {lineno}: invalid host token {raw_token!r}")
                continue

            if addr.is_unspecified or addr.is_loopback:
                continue
            if isinstance(addr, ipaddress.IPv4Address):
                ipv4_nets.add(ipaddress.IPv4Network((addr, 32)))
            else:
                ipv6_nets.add(ipaddress.IPv6Network((addr, 128)))

    return domains, ipv4_nets, ipv6_nets, warnings


def build_domain_payload(
    domains: set[str],
    wildcards: list[str],
) -> tuple[list[str], int]:
    """Build ordered domain rule payload with '+.<wildcard>' entries followed by sorted exact domains."""
    wildcard_set = set(wildcards)
    exact_domains = sorted(
        domain for domain in domains if not is_covered_by_wildcard(domain, wildcard_set)
    )
    payload = [f"+.{wildcard}" for wildcard in wildcards] + exact_domains
    return payload, len(exact_domains)


def build_ip_payload(
    ipv4_nets: set[ipaddress.IPv4Network],
    ipv6_nets: set[ipaddress.IPv6Network],
) -> list[str]:
    """Build numerically sorted IPv4 then IPv6 CIDR payload."""
    sorted_v4 = sorted(ipv4_nets, key=lambda n: (int(n.network_address), n.prefixlen))
    sorted_v6 = sorted(ipv6_nets, key=lambda n: (int(n.network_address), n.prefixlen))
    return [str(net) for net in sorted_v4] + [str(net) for net in sorted_v6]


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
        description="Sync upstream Adobe block hosts into Clash/Stash rule-provider YAML files."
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
        "--domain-out",
        type=Path,
        default=REPO_ROOT / "Adobe-Genuine-Block.yaml",
        help="Output path for domain rule-provider YAML (default: %(default)s)",
    )
    parser.add_argument(
        "--ip-out",
        type=Path,
        default=REPO_ROOT / "Adobe-Genuine-Block-IP.yaml",
        help="Output path for ipcidr rule-provider YAML (default: %(default)s)",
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

    domains, ipv4_nets, ipv6_nets, warnings = parse_hosts(hosts_text)
    for warning in warnings:
        print(f"Warning: {warning}", file=sys.stderr)

    if len(domains) < args.min_domains:
        print(
            f"Error: parsed only {len(domains)} unique domains (< --min-domains={args.min_domains}); "
            "refusing to overwrite output files.",
            file=sys.stderr,
        )
        return 1

    domain_payload, exact_count = build_domain_payload(domains, wildcards)
    ip_payload = build_ip_payload(ipv4_nets, ipv6_nets)

    domain_yaml = render_yaml(domain_payload, behavior="domain")
    ip_yaml = render_yaml(ip_payload, behavior="ipcidr")

    args.domain_out.parent.mkdir(parents=True, exist_ok=True)
    args.ip_out.parent.mkdir(parents=True, exist_ok=True)
    args.domain_out.write_text(domain_yaml, encoding="utf-8", newline="\n")
    args.ip_out.write_text(ip_yaml, encoding="utf-8", newline="\n")

    print(
        f"Synced {len(domains)} upstream domains -> {len(domain_payload)} domain rules "
        f"({len(wildcards)} wildcards + {exact_count} exact) -> {args.domain_out}; "
        f"{len(ip_payload)} IP rules ({len(ipv4_nets)} IPv4 + {len(ipv6_nets)} IPv6) -> {args.ip_out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
