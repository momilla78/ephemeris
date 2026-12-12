"""The offline demo: what anyone sees first after cloning.

The README, the screenshots and the portfolio video tell one story; these tests
keep the committed demo data telling it.
"""

import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

SNAPSHOTS = os.path.join(ROOT, "examples", "snapshots")


def latest():
    files = sorted(f for f in os.listdir(SNAPSHOTS) if f.endswith(".json"))
    with open(os.path.join(SNAPSHOTS, files[-1])) as fh:
        return json.load(fh), len(files)


class TestDemoData(unittest.TestCase):
    def test_about_sixty_days(self):
        self.assertGreaterEqual(latest()[1], 60)

    def test_the_story_is_all_there(self):
        kinds = {s["kind"] for s in latest()[0]["signals"]}
        for kind in ("orphan_resource", "aws_account_unregistered", "dormant_spend",
                     "cost_spike", "cost_source_missing", "cve_accepted", "deprecation",
                     "cert_expiring", "dns_dangling", "review_finding", "site_finding"):
            self.assertIn(kind, kinds)

    def test_collection_ran_clean(self):
        self.assertEqual(latest()[0]["errors"], [])


class TestDemoBuild(unittest.TestCase):
    def test_page_carries_no_local_path(self):
        import run
        self.assertEqual(run.demo(), 0)
        with open(os.path.join(ROOT, "dist", "index.html")) as fh:
            page = fh.read()
        self.assertIn("Ephemeris", page)
        self.assertNotIn(ROOT, page)
        self.assertNotIn(os.path.expanduser("~"), page)


if __name__ == "__main__":
    unittest.main()
