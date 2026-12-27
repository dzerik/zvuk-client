"""Contract checks for the dependency audit gate."""

import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

from audit_policy import check


class AuditPolicyTest(unittest.TestCase):
    def setUp(self):
        self.advisory = {
            "ghsa_id": "GHSA-rr9w-vmjp-9cg9",
            "cve_id": "CVE-2026-137940",
            "type": "reviewed",
            "withdrawn_at": None,
            "severity": "medium",
            "vulnerabilities": [
                {
                    "package": {"ecosystem": "pip", "name": "Pillow"},
                    "vulnerable_version_range": "<= 13.0.0",
                    "first_patched_version": None,
                }
            ],
        }
        self.finding = {
            "id": self.advisory["cve_id"],
            "aliases": [self.advisory["ghsa_id"]],
            "fix_versions": [],
        }
        self.core = {"name": "httpx", "version": "0.29.0", "vulns": []}
        self.extra = {"name": "pillow", "version": "13.0.0", "vulns": [self.finding]}
        self.all_pins = {"httpx": "0.29.0", "pillow": "13.0.0"}
        self.required = {"httpx": "0.29.0"}

    def assess(self, status=1):
        with redirect_stdout(StringIO()), patch("audit_policy.lookup", return_value=self.advisory):
            return check(status, [self.core, self.extra], self.all_pins, self.required)

    def test_unpatched_optional_vulnerability_is_reported(self):
        with patch("builtins.print") as output:
            self.assertEqual(self.assess(), 0)
        self.assertIn("::warning::", str(output.call_args_list))
        self.assertIn("CVE-2026-137940", str(output.call_args_list))

    def test_stricter_severity_or_no_rating_blocks(self):
        for level in ("high", "critical", "unknown", None):
            with self.subTest(level=level):
                self.advisory["severity"] = level
                self.assertEqual(self.assess(), 1)

    def test_runtime_even_when_transitive_blocks(self):
        self.required.update(self.all_pins)
        self.assertEqual(self.assess(), 1)

    def test_fix_in_either_source_blocks(self):
        self.finding["fix_versions"] = ["14"]
        self.assertEqual(self.assess(), 1)
        self.finding["fix_versions"] = []
        self.advisory["vulnerabilities"][0]["first_patched_version"] = "14"
        self.assertEqual(self.assess(), 1)

    def test_wrong_package_or_version_or_unverified_advisory_blocks(self):
        item = self.advisory["vulnerabilities"][0]
        item["vulnerable_version_range"] = "<10"
        self.assertEqual(self.assess(), 1)
        item["vulnerable_version_range"] = "<=13"
        item["package"]["name"] = "another-package"
        self.assertEqual(self.assess(), 1)
        self.finding["aliases"] = []
        self.assertEqual(self.assess(), 1)

    def test_missing_package_in_report_blocks(self):
        self.all_pins["missing"] = "1"
        self.assertEqual(self.assess(), 1)

    def test_incomplete_runtime_resolution_blocks(self):
        self.required["httpx"] = "0.28.1"
        self.assertEqual(self.assess(), 1)

    def test_audit_error_or_inconsistent_status_blocks(self):
        self.assertEqual(self.assess(2), 1)
        self.assertEqual(self.assess(0), 1)
        self.extra["vulns"] = []
        self.assertEqual(self.assess(1), 1)
        self.assertEqual(self.assess(0), 0)

    def test_warning_cannot_hide_a_second_finding(self):
        self.advisory["severity"] = "low"
        self.assertEqual(self.assess(), 0)
        self.extra["vulns"].append(dict(self.finding, fix_versions=["14"]))
        self.assertEqual(self.assess(), 1)

    def test_unavailable_advisory_fails_closed(self):
        with (
            patch("audit_policy.lookup", side_effect=OSError("offline")),
            self.assertRaises(OSError),
        ):
            check(1, [self.core, self.extra], self.all_pins, self.required)
