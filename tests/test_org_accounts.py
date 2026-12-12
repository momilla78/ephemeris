"""Accounts of the organisation that the registry does not name."""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "lambda"))

from collectors.cost_ledger import CostLedgerCollector  # noqa: E402
from core.registry import Project, build_attribution_index  # noqa: E402
from org_accounts import get_org_accounts  # noqa: E402

PROJECTS = [
    Project({"name": "app", "status": "active",
             "cloud": {"aws_accounts": [{"id": "111", "region": "eu-central-1"}]}}),
    Project({"name": "org", "status": "production",
             "cloud": {"aws_accounts": [{"id": "999", "region": "eu-central-1",
                                         "inventory": False}]}}),
]


def run(org):
    payload = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "accounts": {"111": "app"}, "cost": {}, "resources": {}}
    if org is not None:
        payload["org_accounts"] = org
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        json.dump(payload, fh)
    os.environ["EPHEMERIS_LEDGER_SOURCE"] = fh.name
    try:
        ctx = {"projects": PROJECTS, "index": build_attribution_index(PROJECTS), "rules": {}}
        return [s for s in CostLedgerCollector(ctx).run().signals
                if s.kind in ("aws_account_unregistered", "org_accounts_unreadable")]
    finally:
        os.unlink(fh.name)
        os.environ.pop("EPHEMERIS_LEDGER_SOURCE", None)


def account(name, status="ACTIVE"):
    return {"name": name, "status": status}


class TestOrgAccounts(unittest.TestCase):
    def test_registered_accounts_are_quiet_even_without_inventory(self):
        self.assertEqual(run({"111": account("app"), "999": account("mgmt")}), [])

    def test_unknown_active_account_is_reported_without_its_id_in_the_title(self):
        found = run({"111": account("app"), "222": account("new-thing")})
        self.assertEqual([s.kind for s in found], ["aws_account_unregistered"])
        self.assertIn("new-thing", found[0].title)
        self.assertNotIn("222", found[0].title)
        self.assertIn("222", found[0].detail)

    def test_suspended_account_is_skipped(self):
        self.assertEqual(run({"222": account("old", "SUSPENDED")}), [])

    def test_unreadable_list_is_reported(self):
        found = run({"error": "AccessDeniedException"})
        self.assertEqual([s.kind for s in found], ["org_accounts_unreadable"])

    def test_data_without_the_block_is_ignored(self):
        self.assertEqual(run(None), [])


class FakeOrganizations:
    def get_paginator(self, name):
        assert name == "list_accounts"
        return self

    def paginate(self):
        return iter([{"Accounts": [{"Id": "111", "Name": "app", "Status": "ACTIVE",
                                    "Email": "private@example.com"}]}])


class FakeSession:
    def client(self, name, region_name=None):
        assert name == "organizations"
        return FakeOrganizations()


class TestGetOrgAccounts(unittest.TestCase):
    def test_publishes_id_name_and_status_but_not_the_email(self):
        self.assertEqual(get_org_accounts(FakeSession()),
                         {"111": {"name": "app", "status": "ACTIVE"}})


if __name__ == "__main__":
    unittest.main()
