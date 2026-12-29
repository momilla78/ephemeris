"""Failures that used to look like good news."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from collectors import github, security  # noqa: E402
from collectors.hygiene import is_sensitive_name  # noqa: E402
from core import snapshot  # noqa: E402
from core.models import CostPoint  # noqa: E402
from core.registry import Project  # noqa: E402
from core.rules import apply_rules  # noqa: E402

NOW = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
META = {"pushed_at": NOW, "html_url": "", "default_branch": "main"}


def run(name, conclusion, workflow=1, event="push"):
    return {"name": name, "workflow_id": workflow, "conclusion": conclusion, "event": event,
            "head_branch": "main", "created_at": NOW, "html_url": "https://github.com/x"}


def collect(answers, status="active"):
    def gh(path):
        for part, answer in answers.items():
            if part in path:
                if isinstance(answer, Exception):
                    raise answer
                return answer
        return META if path == "repos/o/r" else None
    project = Project({"name": "p", "repo": "o/r", "status": status})
    with mock.patch.object(github, "_gh", gh):
        return github.GitHubCollector({"projects": [project], "rules": {}}).run()


def finished(code, out="", err=""):
    return subprocess.CompletedProcess([], code, out, err)


class TestGh(unittest.TestCase):
    def call(self, **kwargs):
        with mock.patch.object(github.subprocess, "run", **kwargs):
            return github._gh("repos/o/r?x=1")

    def test_absent_is_none(self):
        self.assertIsNone(self.call(return_value=finished(1, err="gh: Not Found (HTTP 404)")))

    def test_no_answer_raises(self):
        for kwargs in ({"return_value": finished(1, err="gh: Server Error (HTTP 502)")},
                       {"return_value": finished(1, err="API rate limit exceeded (HTTP 403)")},
                       {"return_value": finished(4, err="gh auth login")},
                       {"return_value": finished(0, out="<html>")},
                       {"side_effect": subprocess.TimeoutExpired("gh", 60)}):
            with self.assertRaises(github.GhError):
                self.call(**kwargs)

    def test_a_failure_is_an_error_not_a_clean_repo(self):
        result = collect({"dependabot": github.GhError("gh api x: exit 1")})
        self.assertEqual(len(result.errors), 1)
        self.assertNotIn("cve_scanning_off", [s.kind for s in result.signals])


class TestCi(unittest.TestCase):
    def ci(self, runs, status="active"):
        signals = collect({"actions/runs": {"workflow_runs": runs}}, status).signals
        return [(s.kind, s.severity, s.title) for s in signals if s.kind.startswith("ci_")]

    def test_last_run_of_each_workflow(self):
        self.assertEqual(self.ci([run("CI", "failure"), run("CI", "success"),
                                  run("Lint", "success", 2), run("Lint", "failure", 2)]),
                         [("ci_failing", "medium", "CI failing: CI")])

    def test_cancelled_runs_and_github_own_runs_do_not_count(self):
        self.assertEqual(self.ci([run("CI", "cancelled"), run("CI", "success"),
                                  run("Graph Update", "failure", 9, "dynamic"),
                                  run("PR", "failure", 8, "pull_request")]), [])

    def test_dormant_is_low(self):
        self.assertEqual(self.ci([run("CI", "failure")], "dormant"),
                         [("ci_dormant_failing", "low", "CI failing: CI")])


class TestIds(unittest.TestCase):
    def test_the_same_problem_keeps_its_id_while_the_amount_grows(self):
        rules = {"cost": {"portfolio_monthly_budget": 5, "dormant_project_monthly": 1}}
        projects = [Project({"name": "p", "status": "dormant"})]
        ids = [{s.id for s in apply_rules(projects, [], [CostPoint(
            provider="aws", project="p", service="s", month="2026-12", amount=amount,
            account="1")], rules)} for amount in (6.0, 6.4)]
        self.assertEqual(len(ids[0]), 2)
        self.assertEqual(ids[0], ids[1])


class TestNewSpend(unittest.TestCase):
    def test_spend_from_zero(self):
        def spikes(amount, project="p"):
            old = CostPoint(provider="aws", project="q", service="s", month="2026-11",
                            amount=1.0, account="2")
            new = CostPoint(provider="aws", project=project, service="s", month="2026-12",
                            amount=amount, account="1")
            return [s.project for s in apply_rules([], [], [old, new], {"cost": {}})
                    if s.kind == "cost_spike"]
        self.assertEqual((spikes(50.0), spikes(50.0, None), spikes(4.0)), (["p"], [None], []))


class TestSmall(unittest.TestCase):
    def test_a_fixed_alert_is_not_known(self):
        alerts = [{"state": s, "security_advisory": {"ghsa_id": s}}
                  for s in ("open", "fixed", "dismissed")]
        with mock.patch.object(security, "_gh", lambda path: alerts):
            self.assertEqual(security.SecurityCollector({"projects": []})._dependabot_ids("o/r"),
                             {"open", "dismissed"})

    def test_names_of_the_gitignore(self):
        for name in (".env.production", "a/credentials.json", "x.tfstate", "id_rsa"):
            self.assertTrue(is_sensitive_name(name), name)
        for name in (".env.example", "terraform.tfvars.example", "src/keys.py"):
            self.assertFalse(is_sensitive_name(name), name)

    def test_a_partial_run_leaves_the_snapshot_alone(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(snapshot, "SNAPSHOT_DIR", os.path.join(tmp, "s")), \
                mock.patch.object(snapshot, "LATEST", os.path.join(tmp, "latest.json")):
            path = snapshot.write_snapshot({"date": "2026-12-23", "n": 1})
            snapshot.write_snapshot({"date": "2026-12-23", "n": 0}, complete=False)
            with open(path) as fh:
                self.assertEqual(json.load(fh)["n"], 1)


if __name__ == "__main__":
    unittest.main()
