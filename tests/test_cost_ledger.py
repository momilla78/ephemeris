"""Tests for the Cost Ledger collector.

The fixture mirrors the exact shape lambda/handler.py writes, so a change
to that shape breaks a test here rather than silently emptying the
dashboard.
"""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from collectors.cost_ledger import CostLedgerCollector  # noqa: E402
from core.registry import Project, build_attribution_index  # noqa: E402

PROJECTS = [
    Project({"name": "harbor_vpn", "status": "active",
             "cloud": {"aws_accounts": [{"id": "111122223333",
                                         "region": "eu-south-1"}]}}),
    Project({"name": "QuizNight", "status": "archived",
             "cloud": {"aws_accounts": [{"id": "444455556666",
                                         "region": "eu-central-1"}]}}),
]


def fixture(generated_at):
    return {
        "generated_at": generated_at,
        "accounts": {"111122223333": "harbor-vpn"},
        "cost": {
            "month_start": "2026-09-01",
            "mtd_total": 3.5,
            "forecast_total": 9.0,
            "per_project": [
                {"account_id": "111122223333", "project": "harbor-vpn",
                 "mtd_total": 3.5,
                 "services": [{"service": "EC2", "amount": 3.0},
                              {"service": "VPC", "amount": 0.5}]},
                {"account_id": "444455556666", "project": "quiznight",
                 "mtd_total": 0.0, "services": []},
            ],
        },
        "resources": {
            "harbor_vpn": [
                {"arn": "arn:aws:ec2:eu-south-1:111122223333:instance/i-abc",
                 "type": "ec2:instance", "tags": {"Project": "harbor_vpn"}},
                # S3 ARNs carry no account id, and this bucket's Project tag
                # uses the terraform account name rather than the registry
                # name. Both used to split it off into a phantom project.
                {"arn": "arn:aws:s3:::dev-vpn-uploads",
                 "type": "s3:", "tags": {"Project": "harbor-vpn"}},
            ],
            "QuizNight": [],
        },
    }


class TestCostLedgerCollector(unittest.TestCase):
    def test_additional_account_belongs_to_its_project(self):
        projects = [Project({"name": "northwind-shop", "status": "production", "cloud": {
            "aws_accounts": [
                {"id": "111122223333", "region": "eu-central-1"},
                {"id": "444455556666", "region": "eu-central-1", "label": "vault"}]}})]
        payload = fixture(datetime.now(timezone.utc).isoformat())
        payload["accounts"] = {"111122223333": "northwind-shop",
                               "444455556666": "northwind-shop-vault"}
        payload["resources"] = {
            "northwind-shop": [{"arn": "arn:aws:s3:::main", "type": "s3:", "tags": {}}],
            "northwind-shop-vault": [{"arn": "arn:aws:s3:::copy", "type": "s3:", "tags": {}}]}
        payload["dns"] = {"northwind-shop": {"zones": []},
                          "northwind-shop-vault": {"error": "AccessDenied"}}

        result = self._run(payload, projects)

        self.assertEqual([(c.project, c.account) for c in result.components],
                         [("northwind-shop", "111122223333"), ("northwind-shop", "444455556666")])
        self.assertEqual([s.project for s in result.signals if s.kind == "dns_unreadable"],
                         ["northwind-shop"])
        self.assertNotIn("account_not_inventoried", [s.kind for s in result.signals])

    def _run(self, payload, projects=PROJECTS):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            json.dump(payload, fh)
            path = fh.name
        os.environ["EPHEMERIS_LEDGER_SOURCE"] = path
        try:
            ctx = {"projects": projects,
                   "index": build_attribution_index(projects), "rules": {}}
            return CostLedgerCollector(ctx).run()
        finally:
            os.unlink(path)
            os.environ.pop("EPHEMERIS_LEDGER_SOURCE", None)

    def test_closed_months_become_cost_points(self):
        payload = fixture(datetime.now(timezone.utc).isoformat())
        payload["cost"]["closed_months"] = [{
            "month_start": "2026-08-01",
            "per_project": [{"account_id": "111122223333",
                             "services": [{"service": "EC2", "amount": 2.0}]}],
        }]
        costs = self._run(payload).costs
        self.assertEqual({c.month for c in costs}, {"2026-08", "2026-09"})
        self.assertEqual([c.project for c in costs if c.month == "2026-08"], ["harbor_vpn"])

    @staticmethod
    def _now():
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def test_costs_are_attributed_by_account(self):
        result = self._run(fixture(self._now()))
        vpn = [c for c in result.costs if c.project == "harbor_vpn"]
        self.assertEqual(len(vpn), 2)
        self.assertAlmostEqual(sum(c.amount for c in vpn), 3.5)
        self.assertEqual({c.month for c in vpn}, {"2026-09"})

    def test_zero_cost_accounts_produce_no_points(self):
        result = self._run(fixture(self._now()))
        self.assertEqual(
            [c for c in result.costs if c.project == "QuizNight"], [])

    def test_components_carry_region_and_project(self):
        result = self._run(fixture(self._now()))
        self.assertEqual(len(result.components), 2)
        comp = result.components[0]
        self.assertEqual(comp.project, "harbor_vpn")
        self.assertEqual(comp.region, "eu-south-1")
        self.assertEqual(comp.service, "ec2")
        self.assertFalse(comp.is_orphan)

    def test_accountless_arn_stays_with_its_project(self):
        """S3 has no account in its ARN and may carry a differently-named
        Project tag; neither may create a second project."""
        result = self._run(fixture(self._now()))
        self.assertEqual({c.project for c in result.components}, {"harbor_vpn"})

    def test_accountless_arn_inherits_the_account(self):
        result = self._run(fixture(self._now()))
        bucket = [c for c in result.components if c.service == "s3"][0]
        self.assertEqual(bucket.account, "111122223333")

    def test_forecast_is_carried_as_a_signal(self):
        result = self._run(fixture(self._now()))
        forecast = [s for s in result.signals if s.kind == "cost_forecast"]
        self.assertEqual(len(forecast), 1)
        self.assertAlmostEqual(forecast[0].value, 9.0)

    def test_fresh_data_raises_no_staleness_signal(self):
        result = self._run(fixture(self._now()))
        self.assertEqual([s for s in result.signals if s.kind == "stale_data"], [])

    def test_stale_data_is_flagged(self):
        old = (datetime.now(timezone.utc) - timedelta(hours=72)).isoformat(
            timespec="seconds")
        result = self._run(fixture(old))
        stale = [s for s in result.signals if s.kind == "stale_data"]
        self.assertEqual(len(stale), 1)
        self.assertEqual(stale[0].severity, "high")

    @staticmethod
    def _uninventoried(result):
        return [s for s in result.signals if s.kind == "account_not_inventoried"]

    def test_registered_account_missing_from_ledger_is_flagged(self):
        result = self._run(fixture(self._now()))  # QuizNight is not in `accounts`
        found = self._uninventoried(result)
        self.assertEqual([s.project for s in found], ["QuizNight"])
        self.assertIn("444455556666", found[0].detail)
        self.assertNotIn("444455556666", found[0].title)  # titles reach Slack

    def test_account_without_read_only_role_is_not_flagged(self):
        projects = [
            PROJECTS[0],
            Project({"name": "management", "status": "active",
                     "cloud": {"aws_accounts": [{"id": "123456789012",
                                                 "region": "eu-central-1",
                                                 "inventory": False}]}}),
        ]
        self.assertEqual(self._uninventoried(self._run(fixture(self._now()), projects)), [])

    def test_inventoried_accounts_raise_nothing(self):
        self.assertEqual(
            self._uninventoried(self._run(fixture(self._now()), PROJECTS[:1])), [])

    def test_data_without_account_list_is_not_compared(self):
        payload = fixture(self._now())
        del payload["accounts"]
        self.assertEqual(self._uninventoried(self._run(payload)), [])

    def test_missing_source_is_reported_not_crashed(self):
        os.environ.pop("EPHEMERIS_LEDGER_SOURCE", None)
        ctx = {"projects": PROJECTS,
               "index": build_attribution_index(PROJECTS), "rules": {}}
        result = CostLedgerCollector(ctx).run()
        self.assertEqual(result.costs, [])
        self.assertEqual([s.kind for s in result.signals], ["cost_source_missing"])

    def test_unreachable_source_is_reported_not_crashed(self):
        os.environ["EPHEMERIS_LEDGER_SOURCE"] = "/nonexistent/data.json"
        try:
            ctx = {"projects": PROJECTS,
                   "index": build_attribution_index(PROJECTS), "rules": {}}
            result = CostLedgerCollector(ctx).run()
        finally:
            os.environ.pop("EPHEMERIS_LEDGER_SOURCE", None)
        self.assertEqual([s.kind for s in result.signals], ["collector_no_access"])


if __name__ == "__main__":
    unittest.main()
