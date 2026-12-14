import io
import ipaddress
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import sync_rules  # noqa: E402


class TestSyncRules(unittest.TestCase):
    def test_parse_hosts_various_entries_and_warnings(self) -> None:
        raw_hosts = """
        # Full line comment

        0.0.0.0 localhost
        127.0.0.1 localhost.localdomain Broadcasthost
        ::1 ip6-localhost
        0.0.0.0 0.0.0.0
        0.0.0.0 127.0.0.1
        0.0.0.0 ::
        0.0.0.0 ::1
        0.0.0.0 Example.Adobe.COM # inline comment
        127.0.0.1 practivate.adobe.
        :: foo.adobe.io bar.adobe.io
        0.0.0.0 192.150.14.69
        0.0.0.0 3.208.248.199
        0.0.0.0 2001:db8::1
        0.0.0.0 198.51.100.0/24
        0.0.0.0 2001:db8:1::/48
        not_an_ip bad.example.com
        0.0.0.0
        0.0.0.0 invalid..domain
        0.0.0.0 singlelabel
        """
        domains, ipv4_nets, ipv6_nets, warnings = sync_rules.parse_hosts(raw_hosts)

        self.assertEqual(
            domains,
            {
                "example.adobe.com",
                "practivate.adobe",
                "foo.adobe.io",
                "bar.adobe.io",
            },
        )
        self.assertEqual(
            ipv4_nets,
            {
                ipaddress.IPv4Network("192.150.14.69/32"),
                ipaddress.IPv4Network("3.208.248.199/32"),
                ipaddress.IPv4Network("198.51.100.0/24"),
            },
        )
        self.assertEqual(
            ipv6_nets,
            {
                ipaddress.IPv6Network("2001:db8::1/128"),
                ipaddress.IPv6Network("2001:db8:1::/48"),
            },
        )
        self.assertEqual(len(warnings), 4)

    def test_load_wildcards_normalization_dedup_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            wildcards_path = Path(tmpdir) / "wildcards.txt"
            wildcards_path.write_text(
                "\n".join(
                    [
                        "# comment",
                        "",
                        "  +.Adobe.IO.  # inline",
                        ".adobestats.io",
                        "sub.adobe.io",
                        "adobe.io",
                        "demdex.net.",
                        "sub.sub.demdex.net",
                    ]
                ),
                encoding="utf-8",
            )
            loaded = sync_rules.load_wildcards(wildcards_path)
            self.assertEqual(loaded, ["adobe.io", "adobestats.io", "demdex.net"])

            invalid_path = Path(tmpdir) / "bad_wildcards.txt"
            invalid_path.write_text("adobe.io\nnot_a_domain\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                sync_rules.load_wildcards(invalid_path)

    def test_is_covered_by_wildcard_and_build_domain_payload(self) -> None:
        wildcards = ["adobe.io", "adobestats.io"]
        wildcard_set = set(wildcards)

        self.assertTrue(sync_rules.is_covered_by_wildcard("adobe.io", wildcard_set))
        self.assertTrue(sync_rules.is_covered_by_wildcard("ic.adobe.io", wildcard_set))
        self.assertTrue(sync_rules.is_covered_by_wildcard("a.b.adobestats.io", wildcard_set))
        self.assertFalse(sync_rules.is_covered_by_wildcard("notadobe.io", wildcard_set))
        self.assertFalse(sync_rules.is_covered_by_wildcard("adobe.com", wildcard_set))

        domains = {
            "adobe.io",
            "ic.adobe.io",
            "x.y.adobestats.io",
            "notadobe.io",
            "zeta.adobe.com",
            "alpha.adobe.com",
        }
        payload, exact_count = sync_rules.build_domain_payload(domains, wildcards)
        self.assertEqual(exact_count, 3)
        self.assertEqual(
            payload,
            [
                "+.adobe.io",
                "+.adobestats.io",
                "alpha.adobe.com",
                "notadobe.io",
                "zeta.adobe.com",
            ],
        )

    def test_build_ip_payload_numerical_sort_and_v4_before_v6(self) -> None:
        ipv4_nets = {
            ipaddress.IPv4Network("192.150.14.69/32"),
            ipaddress.IPv4Network("13.227.103.57/32"),
            ipaddress.IPv4Network("3.208.248.199/32"),
            ipaddress.IPv4Network("3.208.248.0/24"),
        }
        ipv6_nets = {
            ipaddress.IPv6Network("2606:4700::1/128"),
            ipaddress.IPv6Network("2001:db8::1/128"),
        }
        payload = sync_rules.build_ip_payload(ipv4_nets, ipv6_nets)
        self.assertEqual(
            payload,
            [
                "3.208.248.0/24",
                "3.208.248.199/32",
                "13.227.103.57/32",
                "192.150.14.69/32",
                "2001:db8::1/128",
                "2606:4700::1/128",
            ],
        )

    def test_render_yaml_format_empty_and_deterministic(self) -> None:
        rendered_1 = sync_rules.render_yaml(["+.adobe.io", "activate.adobe.com"], "domain")
        rendered_2 = sync_rules.render_yaml(["+.adobe.io", "activate.adobe.com"], "domain")
        self.assertEqual(rendered_1, rendered_2)
        self.assertEqual(
            rendered_1,
            "# Source: https://github.com/ethanaicode/Adobe-Block-Hosts-List\n"
            "# Behavior: domain\n"
            "payload:\n"
            "  - '+.adobe.io'\n"
            "  - 'activate.adobe.com'\n",
        )

        empty_yaml = sync_rules.render_yaml([], "ipcidr")
        self.assertEqual(
            empty_yaml,
            "# Source: https://github.com/ethanaicode/Adobe-Block-Hosts-List\n"
            "# Behavior: ipcidr\n"
            "payload: []\n",
        )

    def test_main_end_to_end_and_min_domains_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            wildcards_path = tmp / "wildcards.txt"
            hosts_path = tmp / "hosts"
            domain_out = tmp / "domain.yaml"
            ip_out = tmp / "ip.yaml"

            wildcards_path.write_text("adobe.io\n", encoding="utf-8")
            hosts_path.write_text(
                "\n".join(
                    [
                        "0.0.0.0 192.150.14.69",
                        "0.0.0.0 3.208.248.199",
                        "0.0.0.0 ic.adobe.io",
                        "0.0.0.0 activate.adobe.com",
                        "0.0.0.0 genuine.adobe.com",
                    ]
                ),
                encoding="utf-8",
            )

            stdout = io.StringIO()
            stderr = io.StringIO()
            with patch("sys.stdout", stdout), patch("sys.stderr", stderr):
                rc = sync_rules.main(
                    [
                        "--input",
                        str(hosts_path),
                        "--wildcards",
                        str(wildcards_path),
                        "--domain-out",
                        str(domain_out),
                        "--ip-out",
                        str(ip_out),
                        "--min-domains",
                        "3",
                    ]
                )
            self.assertEqual(rc, 0)
            original_domain_content = domain_out.read_text(encoding="utf-8")
            original_ip_content = ip_out.read_text(encoding="utf-8")
            self.assertIn("  - '+.adobe.io'\n", original_domain_content)
            self.assertIn("  - 'activate.adobe.com'\n", original_domain_content)
            self.assertIn("  - 'genuine.adobe.com'\n", original_domain_content)
            self.assertNotIn("ic.adobe.io", original_domain_content)
            self.assertIn("  - '3.208.248.199/32'\n", original_ip_content)
            self.assertIn("  - '192.150.14.69/32'\n", original_ip_content)

            # Now test --min-domains guard: should fail and NOT overwrite existing outputs
            hosts_path.write_text("0.0.0.0 onlyone.adobe.com\n", encoding="utf-8")
            stderr_guard = io.StringIO()
            with patch("sys.stderr", stderr_guard):
                rc_fail = sync_rules.main(
                    [
                        "--input",
                        str(hosts_path),
                        "--wildcards",
                        str(wildcards_path),
                        "--domain-out",
                        str(domain_out),
                        "--ip-out",
                        str(ip_out),
                        "--min-domains",
                        "50",
                    ]
                )
            self.assertEqual(rc_fail, 1)
            self.assertEqual(domain_out.read_text(encoding="utf-8"), original_domain_content)
            self.assertEqual(ip_out.read_text(encoding="utf-8"), original_ip_content)


if __name__ == "__main__":
    unittest.main()
