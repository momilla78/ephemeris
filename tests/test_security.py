import json
import os
import subprocess
import tempfile
import unittest
from datetime import date
from unittest import mock

from collectors import security
from collectors.security import (SecurityCollector, cvss_severity, is_accepted,
                                 latest_dated)


def proc(stdout="", code=0):
    return subprocess.CompletedProcess([], code, stdout=stdout, stderr="")


def collector(accepted=None, ignore=(), today=date(2026, 12, 8)):
    c = SecurityCollector({"projects": [], "rules": {}})
    c.ignore = set(ignore)
    c.accepted = accepted or []
    c.accepted_count = {}
    c.today = today
    c.tools = {t: "/bin/" + t for t in security.TOOLS}
    return c


def capture(c, scanner, path="/repo", folder="repo", origin="o/r"):
    out = []

    def emit(kind, severity, tool, rule, file, title, detail, action, url=""):
        if rule in c.ignore or is_accepted(c.accepted, ("P", folder), tool, rule, file):
            return
        out.append(dict(kind=kind, severity=severity, rule=rule, file=file,
                        title=title, detail=detail))
    scanner(path, folder, origin, emit)
    return out


class Helpers(unittest.TestCase):
    def test_cvss_bands(self):
        self.assertEqual(cvss_severity("9.8"), "critical")
        self.assertEqual(cvss_severity("7.5"), "high")
        self.assertEqual(cvss_severity("5.3"), "medium")
        self.assertEqual(cvss_severity("1.0"), "low")
        self.assertEqual(cvss_severity(""), "medium")  # unscored is not silent

    def test_accepted_needs_project_tool_rule_and_path(self):
        acc = [{"project": "Atlas_Ingest", "tool": "gitleaks", "rule": "private-key",
                "path": "scripts/*.sh"}]
        self.assertTrue(is_accepted(acc, ("Atlas_Ingest",), "gitleaks", "private-key",
                                    "scripts/create-ca.sh"))
        self.assertFalse(is_accepted(acc, ("Atlas_Ingest",), "gitleaks", "private-key",
                                     "app/main.py"))
        self.assertFalse(is_accepted(acc, ("Other",), "gitleaks", "private-key",
                                     "scripts/create-ca.sh"))
        self.assertFalse(is_accepted(acc, ("Atlas_Ingest",), "semgrep", "private-key",
                                     "scripts/create-ca.sh"))

    def test_latest_dated_ignores_other_names(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("2026-11-01.json", "2026-12-01.json", "notes.md"):
                open(os.path.join(d, name), "w").close()
            day, path = latest_dated(d)
            self.assertEqual(day, date(2026, 12, 1))
            self.assertTrue(path.endswith("2026-12-01.json"))
            self.assertIsNone(latest_dated(os.path.join(d, "missing")))


class Osv(unittest.TestCase):
    REPORT = {"results": [{"source": {"path": "/repo/package-lock.json"}, "packages": [
        {"package": {"name": "next", "version": "15.5.28", "ecosystem": "npm"},
         "vulnerabilities": [{"id": "GHSA-known", "aliases": []}],
         "groups": [{"ids": ["GHSA-known"], "max_severity": "9.1"}]},
        {"package": {"name": "pyasn1", "version": "0.6.4", "ecosystem": "PyPI"},
         "vulnerabilities": [{"id": "GHSA-new", "aliases": ["CVE-1"]}],
         "groups": [{"ids": ["GHSA-new"], "max_severity": "7.5"}]},
    ]}]}

    def test_dependabot_known_advisories_are_left_to_github(self):
        c = collector()
        with mock.patch.object(security, "_gh", return_value=[
                {"security_advisory": {"ghsa_id": "GHSA-known", "identifiers": []}}]), \
             mock.patch.object(security, "_run", return_value=proc(json.dumps(self.REPORT), 1)), \
             mock.patch.object(SecurityCollector, "_venvs", return_value=[]):
            out = capture(c, c._osv)
        self.assertEqual([o["rule"] for o in out], ["pyasn1"])
        self.assertEqual(out[0]["severity"], "high")
        self.assertIn("GHSA-new", out[0]["detail"])

    def test_unexpected_exit_code_raises(self):
        c = collector()
        with mock.patch.object(security, "_gh", return_value=[]), \
             mock.patch.object(security, "_run", return_value=proc("", 2)), \
             mock.patch.object(SecurityCollector, "_venvs", return_value=[]):
            with self.assertRaises(ValueError):
                capture(c, c._osv)


class Gitleaks(unittest.TestCase):
    def test_finding_never_carries_the_match(self):
        finding = [{"RuleID": "aws-access-token", "File": "deploy.sh", "Commit": "abcdef123456",
                    "Date": "2026-10-01T10:00:00Z", "StartLine": 3,
                    "Match": "AKIAREALVALUE", "Secret": "AKIAREALVALUE"}]

        def fake_run(cmd):
            report = cmd[cmd.index("--report-path") + 1]
            with open(report, "w") as fh:
                json.dump(finding, fh)
            self.assertIn("--redact", cmd)
            return proc("", 1)

        c = collector()
        with mock.patch.object(security, "_run", side_effect=fake_run):
            out = capture(c, c._gitleaks)
        self.assertEqual(out[0]["severity"], "high")
        self.assertNotIn("AKIAREALVALUE", json.dumps(out))
        self.assertIn("abcdef12", out[0]["detail"])


class SemgrepTrivy(unittest.TestCase):
    def test_semgrep_groups_lines_of_one_rule_in_one_file(self):
        hits = {"results": [
            {"check_id": "x.y.run-shell-injection", "path": "/repo/.github/w.yml",
             "start": {"line": n}, "extra": {"message": "msg"}} for n in (130, 153)]}
        c = collector()
        with mock.patch.object(security, "_run", return_value=proc(json.dumps(hits))):
            out = capture(c, c._semgrep)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["file"], ".github/w.yml")
        self.assertIn("130, 153", out[0]["detail"])

    def test_trivy_ignored_and_accepted_rules_drop_out(self):
        def mis(rule, sev="HIGH"):
            return {"ID": rule, "Status": "FAIL", "Severity": sev, "Title": "t",
                    "CauseMetadata": {"Resource": "aws_instance.dev", "StartLine": 7}}
        report = {"Results": [{"Target": "infra/main.tf", "Misconfigurations": [
            mis("AWS-0132"), mis("AWS-0031"), mis("AWS-0028"), mis("AWS-0104", "CRITICAL")]}]}
        c = collector(ignore=("AWS-0132",),
                      accepted=[{"project": "P", "tool": "trivy", "rule": "AWS-0031"}])
        with mock.patch.object(security, "_run", return_value=proc(json.dumps(report))):
            out = capture(c, c._trivy)
        self.assertEqual(sorted(o["rule"] for o in out), ["AWS-0028", "AWS-0104"])
        sev = {o["rule"]: o["severity"] for o in out}
        self.assertEqual(sev, {"AWS-0028": "medium", "AWS-0104": "high"})


class ManualLevels(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.reviews = os.path.join(self.tmp.name, "reviews")
        self.scans = os.path.join(self.tmp.name, "site-scans")
        os.makedirs(self.reviews)
        os.makedirs(self.scans)
        self.patches = [mock.patch.object(security, "REVIEWS_DIR", self.reviews),
                        mock.patch.object(security, "SITE_SCANS_DIR", self.scans)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def run_levels(self, c):
        from collectors.base import CollectorResult
        result = CollectorResult()
        c._reviews(result, {"review_every_days": 30})
        c._site_scans(result, {"site_scan_every_days": 90})
        return result.signals

    def test_never_done_means_due(self):
        kinds = {s.kind for s in self.run_levels(collector())}
        self.assertEqual(kinds, {"security_review_due", "site_scan_due"})

    def test_recent_review_is_not_due_and_its_findings_surface(self):
        with open(os.path.join(self.reviews, "2026-12-01.json"), "w") as fh:
            json.dump([{"project": "Pocket_Chat", "severity": "high",
                        "title": "Ownership check missing", "file": "route.ts"}], fh)
        signals = self.run_levels(collector())
        kinds = [s.kind for s in signals]
        self.assertNotIn("security_review_due", kinds)
        finding = [s for s in signals if s.kind == "review_finding"][0]
        self.assertEqual(finding.severity, "high")
        self.assertIn("Ownership check missing", finding.title)

    def test_zap_high_and_medium_only(self):
        day = os.path.join(self.scans, "2026-12-08")
        os.makedirs(day)
        with open(os.path.join(day, "example.com.json"), "w") as fh:
            json.dump({"site": [{"@host": "example.com", "alerts": [
                {"pluginid": "10038", "riskcode": "2", "name": "CSP header not set", "count": "3"},
                {"pluginid": "10096", "riskcode": "0", "name": "Timestamp disclosure"}]}]}, fh)
        signals = [s for s in self.run_levels(collector()) if s.kind == "site_finding"]
        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0].severity, "medium")
        self.assertIn("CSP header not set", signals[0].title)



class TestVenvPackages(unittest.TestCase):
    def test_versions_come_from_metadata_and_nothing_is_executed(self):
        with tempfile.TemporaryDirectory() as tmp:
            venv = os.path.join(tmp, ".venv")
            site = os.path.join(venv, "lib", "python3.11", "site-packages")
            for name, version in (("requests", "2.32.5"), ("PyYAML", "6.0.3")):
                meta = os.path.join(site, "{}-{}.dist-info".format(name, version))
                os.makedirs(meta)
                with open(os.path.join(meta, "METADATA"), "w") as fh:
                    fh.write("Metadata-Version: 2.1\nName: {}\nVersion: {}\n\n"
                             "Name: not-a-header\n".format(name, version))
            open(os.path.join(venv, "pyvenv.cfg"), "w").close()
            # A planted interpreter: if anything ran it, the marker would appear.
            marker = os.path.join(tmp, "ran")
            os.makedirs(os.path.join(venv, "bin"))
            python = os.path.join(venv, "bin", "python")
            with open(python, "w") as fh:
                fh.write("#!/bin/sh\ntouch {}\n".format(marker))
            os.chmod(python, 0o755)

            self.assertEqual(SecurityCollector._venvs(tmp), [venv])
            self.assertEqual(security.venv_packages(venv),
                             ["PyYAML==6.0.3", "requests==2.32.5"])
            self.assertFalse(os.path.exists(marker))

if __name__ == "__main__":
    unittest.main()
