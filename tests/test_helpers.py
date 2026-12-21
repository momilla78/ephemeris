"""Tests for the bundled programs collector. No network: GitHub and osv.dev are stand-ins.

What must never happen: a source that does not answer looking like "up to date".
"""

import base64
import io
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from collectors import helpers  # noqa: E402

LOCK = "# name version url sha\nrestic 0.20.0 https://example.com/r aa\n"
TOOLS = {"restic": {"repo": "restic/restic", "osv": "github.com/restic/restic"}}
GHSA = {"id": "GHSA-aaaa-bbbb-cccc", "aliases": ["GO-2026-1"],
        "database_specific": {"severity": "HIGH"}}
GO = {"id": "GO-2026-1", "aliases": ["GHSA-aaaa-bbbb-cccc"], "database_specific": {}}


def release(tag, body="", **extra):
    return dict({"tag_name": tag, "body": body, "draft": False, "prerelease": False}, **extra)


class TestHelpers(unittest.TestCase):
    def setUp(self):
        self.lock = LOCK
        self.releases = [release("v0.20.0")]
        self.vulns = []
        self.accepted = []
        for target, stand_in in (
                ("_gh", self.gh), ("load_accepted", lambda: self.accepted)):
            patch = mock.patch.object(helpers, target, stand_in)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(helpers.urllib.request, "urlopen", self.osv)
        patch.start()
        self.addCleanup(patch.stop)

    def gh(self, path):
        if "/contents/" in path:
            return self.lock and {"content": base64.b64encode(self.lock.encode()).decode()}
        return self.releases

    def osv(self, request, timeout):
        if self.vulns is None:
            raise OSError("no network")
        self.asked = json.loads(request.data)
        return io.BytesIO(json.dumps({"vulns": self.vulns} if self.vulns else {}).encode())

    def signals(self, **project):
        entry = dict({"name": "App", "status": "production", "repo": "example-org/app",
                      "bundled_programs": "Support/helpers.lock"}, **project)
        run = helpers.HelpersCollector(
            {"rules": {"helpers": {"tools": TOOLS}}, "projects": [entry]}).run()
        self.assertEqual(run.errors, [])
        return run.signals

    def kinds(self, **project):
        return [(s.kind, s.severity) for s in self.signals(**project)]

    def test_up_to_date_is_silent(self):
        self.assertEqual(self.kinds(), [])
        self.assertEqual(self.asked["version"], "0.20.0")

    def test_projects_without_bundled_programs_or_archived_are_skipped(self):
        self.lock = None
        self.assertEqual(self.kinds(bundled_programs=None), [])
        self.assertEqual(self.kinds(status="archived"), [])

    def test_newer_release_is_low_and_compared_as_numbers(self):
        self.releases = [release("v0.9.9"), release("v0.100.0"), release("v0.21.0")]
        (signal,) = self.signals()
        self.assertEqual((signal.kind, signal.severity), ("helper_outdated", "low"))
        self.assertIn("0.20.0 -> 0.100.0", signal.title)
        self.assertIn("update restic to 0.100.0", signal.action)

    def test_drafts_and_prereleases_are_ignored(self):
        self.releases += [release("v0.21.0", prerelease=True), release("v0.22.0", draft=True),
                          release("v0.23.0-rc.1")]
        self.assertEqual(self.kinds(), [])

    def test_a_security_fix_in_any_release_after_ours_counts(self):
        self.releases += [release("v0.21.0", "* Patch security vulnerabilities"),
                          release("v0.22.0", "Faster")]
        (signal,) = self.signals()
        self.assertEqual((signal.kind, signal.severity), ("helper_security_update", "medium"))
        self.assertIn("-> 0.22.0", signal.title)
        self.assertIn("in: 0.21.0.", signal.detail)

    def test_fixes_already_in_our_version_do_not_count(self):
        self.releases = [release("v0.20.0", "CVE-2026-1234"), release("v0.21.0", "Faster")]
        self.assertEqual(self.kinds(), [("helper_outdated", "low")])

    def test_what_announces_a_fix(self):
        for text in ("* Security #22178: Fix ownership", "fixes CVE-2022-41723",
                     "See GHSA-32gq-x56h-299c.", "This fixes a security vulnerability"):
            self.assertTrue(helpers.SECURITY_NOTE.search(text), text)
        for text in ("restoring the security descriptor", "`security.selinux` xattr",
                     "AWS temporary security credentials", "For security reasons"):
            self.assertFalse(helpers.SECURITY_NOTE.search(text), text)

    def test_one_advisory_under_two_ids_is_one_signal_with_its_severity(self):
        self.vulns = [GO, GHSA]
        self.releases += [release("v0.21.0")]
        (signal,) = self.signals()
        self.assertEqual((signal.kind, signal.severity), ("helper_vulnerable", "high"))
        self.assertIn("GHSA-aaaa-bbbb-cccc", signal.title)
        self.assertNotIn("GO-2026-1", signal.title)

    def test_advisory_without_a_fixed_release(self):
        self.vulns = [GHSA]
        (signal,) = self.signals()
        self.assertIn("No fixed release yet", signal.action)

    def test_accepted_advisory_is_silent(self):
        self.vulns = [GHSA]
        self.accepted = [{"project": "App", "tool": "osv", "rule": GHSA["id"],
                          "path": "restic", "reason": "plugins are not used"}]
        self.assertEqual(self.kinds(), [])

    def test_a_source_that_does_not_answer_is_not_up_to_date(self):
        blind = [("helpers_blind", "medium")]
        self.vulns = None
        self.assertEqual(self.kinds(), blind)
        self.releases = None
        self.assertEqual(self.kinds(), blind * 2)
        self.lock = None
        self.assertEqual(self.kinds(), blind)

    def test_lock_file_not_understood_or_unknown_program(self):
        for lock in ("# only comments\n", "restic\n", "restic latest u s\n", "other 1.0.0 u s\n"):
            self.lock = lock
            self.assertEqual(self.kinds(), [("helpers_blind", "medium")], lock)


if __name__ == "__main__":
    unittest.main()
