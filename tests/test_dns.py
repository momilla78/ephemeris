"""Dangling DNS records, judged from the `dns` block of data.json, and the
Lambda function that builds that block."""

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
from dns_records import get_dns  # noqa: E402

PROJECTS = [Project({"name": "dominio", "status": "production",
                     "cloud": {"aws_accounts": [{"id": "111", "region": "eu-central-1"}]}})]

NS_APP = ["ns-1.awsdns-01.org.", "ns-2.awsdns-02.net."]


def rec(name, *values):
    return {"name": name, "values": list(values)}


def dns_block(parent_records, app_zone=True):
    parent = {"name": "example.com.", "records": [
        rec("example.com.", "ns-9.awsdns-09.com."), *parent_records]}
    block = {"dominio": {"zones": [parent]},
             "app": {"zones": []}}
    if app_zone:
        block["app"]["zones"].append({"name": "app.example.com.", "records": [
            rec("app.example.com.", *NS_APP)]})
    return block


def run(dns):
    payload = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "accounts": {"111": "dominio"}, "cost": {}, "resources": {}}
    if dns is not None:
        payload["dns"] = dns
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        json.dump(payload, fh)
    os.environ["EPHEMERIS_LEDGER_SOURCE"] = fh.name
    try:
        ctx = {"projects": PROJECTS, "index": build_attribution_index(PROJECTS), "rules": {}}
        return CostLedgerCollector(ctx).run().signals
    finally:
        os.unlink(fh.name)
        os.environ.pop("EPHEMERIS_LEDGER_SOURCE", None)


def kinds(signals):
    return [s for s in signals if s.kind.startswith("dns_")]


class TestDanglingDns(unittest.TestCase):
    def test_live_delegation_is_quiet(self):
        self.assertEqual(kinds(run(dns_block([rec("app.example.com.", *NS_APP)]))), [])

    def test_comparison_ignores_case_and_trailing_dot(self):
        records = [rec("APP.example.com", *[v.upper().rstrip(".") for v in NS_APP])]
        self.assertEqual(kinds(run(dns_block(records))), [])

    def test_delegation_to_a_deleted_zone_is_reported(self):
        found = kinds(run(dns_block([rec("app.example.com.", *NS_APP)], app_zone=False)))
        self.assertEqual([(s.kind, s.project, s.severity) for s in found],
                         [("dns_dangling", "dominio", "high")])
        self.assertIn("app.example.com", found[0].title)

    def test_delegation_to_a_recreated_zone_with_other_servers_is_reported(self):
        records = [rec("app.example.com.", "ns-7.awsdns-07.org.")]
        self.assertEqual(len(kinds(run(dns_block(records)))), 1)

    def test_apex_ns_is_never_a_delegation(self):
        self.assertEqual(kinds(run(dns_block([]))), [])

    def test_unreadable_account_is_reported_and_nothing_else_is_judged(self):
        block = dns_block([rec("app.example.com.", *NS_APP)], app_zone=False)
        block["app"] = {"error": "ClientError"}
        found = kinds(run(block))
        self.assertEqual([(s.kind, s.project) for s in found], [("dns_unreadable", "app")])
        self.assertNotIn("ClientError", found[0].title)

    def test_data_without_a_dns_block_is_ignored(self):
        self.assertEqual(kinds(run(None)), [])


class FakePaginator:
    def __init__(self, pages):
        self.pages = pages

    def paginate(self, **kwargs):
        return iter(self.pages)


class FakeClient:
    def __init__(self, pages):
        self.pages = pages

    def get_paginator(self, name):
        return FakePaginator(self.pages[name])


class FakeSession:
    def __init__(self, pages):
        self.client_ = FakeClient(pages)

    def client(self, name, region_name=None):
        return self.client_


class TestGetDns(unittest.TestCase):
    def test_keeps_public_zones_and_ns_records_only(self):
        session = FakeSession(
            {"list_hosted_zones": [{"HostedZones": [
                {"Id": "/hostedzone/Z1", "Name": "example.com.", "Config": {}},
                {"Id": "/hostedzone/Z2", "Name": "internal.", "Config": {"PrivateZone": True}}]}],
             "list_resource_record_sets": [{"ResourceRecordSets": [
                 {"Name": "example.com.", "Type": "TXT", "ResourceRecords": [{"Value": '"secret"'}]},
                 {"Name": "app.example.com.", "Type": "NS",
                  "ResourceRecords": [{"Value": "ns-1."}]}]}]})
        self.assertEqual(get_dns(session), {"zones": [
            {"name": "example.com.", "records": [rec("app.example.com.", "ns-1.")]}]})


if __name__ == "__main__":
    unittest.main()
