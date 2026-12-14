import io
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
        domains, ignored_ip_count, warnings = sync_rules.parse_hosts(raw_hosts)

        self.assertEqual(
            domains,
            {
                "example.adobe.com",
                "practivate.adobe",
                "foo.adobe.io",
                "bar.adobe.io",
            },
        )
        self.assertEqual(ignored_ip_count, 5)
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

    def test_load_excludes_exact_suffix_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            excludes_path = Path(tmpdir) / "excludes.txt"
            excludes_path.write_text(
                "\n".join(
                    [
                        "# comment",
                        "",
                        "  K.SNI.Global.Fastly.Net.  # inline",
                        "crl.verisign.net",
                        "+.Example.ORG.",
                        ".cdn.example.net",
                    ]
                ),
                encoding="utf-8",
            )
            exact_excludes, suffix_excludes = sync_rules.load_excludes(excludes_path)
            self.assertEqual(
                exact_excludes,
                {"k.sni.global.fastly.net", "crl.verisign.net"},
            )
            self.assertEqual(
                suffix_excludes,
                {"example.org", "cdn.example.net"},
            )

            invalid_path = Path(tmpdir) / "bad_excludes.txt"
            invalid_path.write_text("k.sni.global.fastly.net\n+.singlelabel\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                sync_rules.load_excludes(invalid_path)

    def test_is_covered_by_wildcard_and_build_domain_payload(self) -> None:
        wildcards = ["adobe.io", "adobestats.io", "badwildcard.net"]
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
            "k.sni.global.fastly.net",
            "a.fastly-edge.example",
            "sub.badwildcard.net",
        }
        exact_excludes = {"k.sni.global.fastly.net", "ic.adobe.io"}
        suffix_excludes = {"fastly-edge.example", "badwildcard.net"}

        payload, exact_count, excluded_count, conflict_warnings = sync_rules.build_domain_payload(
            domains,
            wildcards,
            exact_excludes=exact_excludes,
            suffix_excludes=suffix_excludes,
        )
        self.assertEqual(exact_count, 3)
        self.assertEqual(excluded_count, 4)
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
        self.assertEqual(len(conflict_warnings), 1)
        self.assertIn("ic.adobe.io", conflict_warnings[0])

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

        empty_yaml = sync_rules.render_yaml([], "domain")
        self.assertEqual(
            empty_yaml,
            "# Source: https://github.com/ethanaicode/Adobe-Block-Hosts-List\n"
            "# Behavior: domain\n"
            "payload: []\n",
        )

    def test_main_end_to_end_and_min_domains_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            wildcards_path = tmp / "wildcards.txt"
            excludes_path = tmp / "excludes.txt"
            hosts_path = tmp / "hosts"
            domain_out = tmp / "domain.yaml"

            wildcards_path.write_text("adobe.io\n", encoding="utf-8")
            excludes_path.write_text(
                "k.sni.global.fastly.net\n+.verisign.net\n",
                encoding="utf-8",
            )
            hosts_path.write_text(
                "\n".join(
                    [
                        "0.0.0.0 192.150.14.69",
                        "0.0.0.0 3.208.248.199",
                        "0.0.0.0 ic.adobe.io",
                        "0.0.0.0 activate.adobe.com",
                        "0.0.0.0 genuine.adobe.com",
                        "0.0.0.0 k.sni.global.fastly.net",
                        "0.0.0.0 crl.verisign.net",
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
                        "--excludes",
                        str(excludes_path),
                        "--domain-out",
                        str(domain_out),
                        "--min-domains",
                        "3",
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertEqual(stderr.getvalue(), "")
            self.assertEqual(sorted(p.name for p in tmp.iterdir()), ["domain.yaml", "excludes.txt", "hosts", "wildcards.txt"])

            original_domain_content = domain_out.read_text(encoding="utf-8")
            self.assertIn("  - '+.adobe.io'\n", original_domain_content)
            self.assertIn("  - 'activate.adobe.com'\n", original_domain_content)
            self.assertIn("  - 'genuine.adobe.com'\n", original_domain_content)
            self.assertNotIn("ic.adobe.io", original_domain_content)
            self.assertNotIn("k.sni.global.fastly.net", original_domain_content)
            self.assertNotIn("crl.verisign.net", original_domain_content)

            # Now test --min-domains guard: should fail and NOT overwrite existing output
            hosts_path.write_text("0.0.0.0 onlyone.adobe.com\n", encoding="utf-8")
            stderr_guard = io.StringIO()
            with patch("sys.stderr", stderr_guard):
                rc_fail = sync_rules.main(
                    [
                        "--input",
                        str(hosts_path),
                        "--wildcards",
                        str(wildcards_path),
                        "--excludes",
                        str(excludes_path),
                        "--domain-out",
                        str(domain_out),
                        "--min-domains",
                        "50",
                    ]
                )
            self.assertEqual(rc_fail, 1)
            self.assertEqual(domain_out.read_text(encoding="utf-8"), original_domain_content)


if __name__ == "__main__":
    unittest.main()
