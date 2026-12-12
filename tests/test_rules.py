"""Tests for the rule engine - the part that turns facts into judgements."""

import datetime
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.models import Component, CostPoint  # noqa: E402
from core.registry import Project, attribute, build_attribution_index  # noqa: E402
from core.rules import _cost_spikes, apply_rules  # noqa: E402

RULES = {
    "cost": {"dormant_project_monthly": 1.0, "spike_ratio": 1.5,
             "spike_min_amount": 2.0, "portfolio_monthly_budget": 50.0},
    "orphans": {"severity": "high", "ignore_services": ["iam"]},
    "hygiene": {"required_tags": ["Project", "Owner"]},
}


def kinds(signals):
    return [s.kind for s in signals]


class TestAttribution(unittest.TestCase):
    def setUp(self):
        self.index = build_attribution_index([
            Project({"name": "alpha", "status": "active",
                     "cloud": {"aws_accounts": ["111"], "gcp_projects": ["g-1"]}}),
        ])

    def test_account_id_wins(self):
        self.assertEqual(attribute(self.index, "aws", "111"), "alpha")

    def test_falls_back_to_project_tag(self):
        self.assertEqual(
            attribute(self.index, "aws", "999", {"Project": "beta"}), "beta")

    def test_unknown_is_orphan(self):
        self.assertIsNone(attribute(self.index, "aws", "999"))

    def test_gcp_uses_its_own_namespace(self):
        self.assertEqual(attribute(self.index, "gcp", "g-1"), "alpha")
        self.assertIsNone(attribute(self.index, "gcp", "111"))


class TestOrphans(unittest.TestCase):
    def test_orphans_are_grouped_and_reported(self):
        comps = [
            Component(provider="aws", service="s3", resource_id="b1", account="999"),
            Component(provider="aws", service="s3", resource_id="b2", account="999"),
            Component(provider="aws", service="lambda", resource_id="f1",
                      account="111", project="alpha"),
        ]
        signals = apply_rules([], comps, [], RULES)
        orphans = [s for s in signals if s.kind == "orphan_resource"]
        self.assertEqual(len(orphans), 1)
        self.assertEqual(orphans[0].value, 2.0)

    def test_ignored_services_are_not_orphans(self):
        comps = [Component(provider="aws", service="iam",
                           resource_id="role/x", account="999")]
        self.assertNotIn("orphan_resource", kinds(apply_rules([], comps, [], RULES)))


class TestMissingTags(unittest.TestCase):
    def test_attributed_but_untagged_is_flagged(self):
        comps = [Component(provider="aws", service="s3", resource_id="b",
                           account="111", project="alpha", tags={"Project": "alpha"})]
        signals = [s for s in apply_rules([], comps, [], RULES)
                   if s.kind == "missing_tags"]
        self.assertEqual(len(signals), 1)
        self.assertIn("Owner", signals[0].detail)

    def test_fully_tagged_is_quiet(self):
        comps = [Component(provider="aws", service="s3", resource_id="b",
                           account="111", project="alpha",
                           tags={"Project": "alpha", "Owner": "alex"})]
        self.assertNotIn("missing_tags", kinds(apply_rules([], comps, [], RULES)))


class TestDormantSpend(unittest.TestCase):
    def setUp(self):
        self.projects = [
            Project({"name": "alpha", "status": "dormant",
                     "kill_switch": "terraform destroy"}),
            Project({"name": "beta", "status": "production"}),
        ]

    def _costs(self, project, amount):
        return [CostPoint(month="2026-09", provider="aws", service="S3",
                          project=project, account="111", amount=amount)]

    def test_dormant_project_with_spend_is_flagged(self):
        signals = [s for s in apply_rules(self.projects, [], self._costs("alpha", 4.0), RULES)
                   if s.kind == "dormant_spend"]
        self.assertEqual(len(signals), 1)
        # The kill switch is surfaced verbatim as the suggested action.
        self.assertEqual(signals[0].action, "terraform destroy")

    def test_production_spend_is_normal(self):
        self.assertNotIn("dormant_spend",
                         kinds(apply_rules(self.projects, [], self._costs("beta", 40.0), RULES)))

    def test_spend_below_threshold_is_ignored(self):
        self.assertNotIn("dormant_spend",
                         kinds(apply_rules(self.projects, [], self._costs("alpha", 0.4), RULES)))

    def test_missing_kill_switch_says_so(self):
        projects = [Project({"name": "alpha", "status": "dormant"})]
        signal = [s for s in apply_rules(projects, [], self._costs("alpha", 4.0), RULES)
                  if s.kind == "dormant_spend"][0]
        self.assertIn("kill_switch", signal.action)


class TestCostSpikes(unittest.TestCase):
    def _two_months(self, before, after):
        return [
            CostPoint(month="2026-08", provider="aws", service="S3",
                      project="alpha", account="111", amount=before),
            CostPoint(month="2026-09", provider="aws", service="S3",
                      project="alpha", account="111", amount=after),
        ]

    def test_spike_is_flagged(self):
        signals = [s for s in apply_rules([], [], self._two_months(2.0, 6.0), RULES)
                   if s.kind == "cost_spike"]
        self.assertEqual(len(signals), 1)
        self.assertAlmostEqual(signals[0].value, 4.0)

    def test_growth_below_ratio_is_quiet(self):
        self.assertNotIn("cost_spike",
                         kinds(apply_rules([], [], self._two_months(4.0, 5.0), RULES)))

    def test_small_absolute_amounts_are_quiet(self):
        # Tripling from 0.10 to 0.30 is noise, not a finding.
        self.assertNotIn("cost_spike",
                         kinds(apply_rules([], [], self._two_months(0.1, 0.3), RULES)))

    def _three_months(self):
        return [CostPoint(month=m, provider="aws", service="Registrar",
                          project="alpha", account="111", amount=a)
                for m, a in (("2026-10", 1.0), ("2026-11", 20.0), ("2026-12", 0.5))]

    def test_closed_month_is_compared_in_the_first_week(self):
        found = _cost_spikes(self._three_months(), RULES, today=datetime.date(2026, 12, 2))
        self.assertEqual([s.title for s in found],
                         ["Sharp spend increase on alpha in 2026-11"])

    def test_closed_month_is_left_alone_after_the_first_week(self):
        self.assertEqual(
            _cost_spikes(self._three_months(), RULES, today=datetime.date(2026, 12, 8)), [])

    def test_title_does_not_change_as_the_month_grows(self):
        titles = {_cost_spikes(self._two_months(2.0, amount), RULES)[0].title
                  for amount in (6.0, 9.0)}
        self.assertEqual(len(titles), 1)

    def test_single_month_produces_no_comparison(self):
        costs = [CostPoint(month="2026-09", provider="aws", service="S3",
                           project="alpha", account="111", amount=99.0)]
        self.assertNotIn("cost_spike", kinds(apply_rules([], [], costs, RULES)))


class TestBudget(unittest.TestCase):
    def test_over_budget_is_critical(self):
        costs = [CostPoint(month="2026-09", provider="aws", service="S3",
                           project="alpha", account="111", amount=60.0)]
        signals = [s for s in apply_rules([], [], costs, RULES) if s.kind == "over_budget"]
        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0].severity, "critical")
        self.assertAlmostEqual(signals[0].value, 10.0)

    def test_within_budget_is_quiet(self):
        costs = [CostPoint(month="2026-09", provider="aws", service="S3",
                           project="alpha", account="111", amount=10.0)]
        self.assertNotIn("over_budget", kinds(apply_rules([], [], costs, RULES)))


if __name__ == "__main__":
    unittest.main()


class TestUnexplainedSpend(unittest.TestCase):
    """A stopped project that bills is not automatically waste.

    The rule under test asks whether someone wrote down why, not whether
    the amount is large. See the deliberate-floor case in core/rules.py.
    """

    RULES = dict(RULES, cost=dict(RULES["cost"], explain_above_monthly=2.0))

    def signals(self, project, amount):
        return apply_rules(
            [project], [],
            [CostPoint(month="2026-09", provider="aws", service="ec2",
                       project=project["name"], account="111", amount=amount)],
            self.RULES)

    def test_silent_when_the_registry_explains_it(self):
        p = Project({"name": "alpha", "status": "active",
                     "cost": {"explanation": "Elastic IP voluto, vedi AGENTS.md"}})
        self.assertNotIn("unexplained_spend", kinds(self.signals(p, 8.0)))

    def test_fires_when_nobody_wrote_it_down(self):
        p = Project({"name": "alpha", "status": "active"})
        self.assertIn("unexplained_spend", kinds(self.signals(p, 8.0)))

    def test_silent_below_the_threshold(self):
        p = Project({"name": "alpha", "status": "active"})
        self.assertNotIn("unexplained_spend", kinds(self.signals(p, 0.5)))

    def test_blank_explanation_does_not_count(self):
        p = Project({"name": "alpha", "status": "active",
                     "cost": {"explanation": "   "}})
        self.assertIn("unexplained_spend", kinds(self.signals(p, 8.0)))

    def test_dormant_is_left_to_its_own_harsher_rule(self):
        """Reporting the same euros twice would dilute the severe finding."""
        p = Project({"name": "alpha", "status": "dormant"})
        found = kinds(self.signals(p, 8.0))
        self.assertIn("dormant_spend", found)
        self.assertNotIn("unexplained_spend", found)

    def test_an_explained_dormant_project_is_softened_not_hidden(self):
        p = Project({"name": "alpha", "status": "dormant",
                     "cost": {"explanation": "Domain registration, kept on purpose"}})
        signal = next(s for s in self.signals(p, 8.0)
                      if s.kind == "dormant_spend")
        self.assertEqual(signal.severity, "medium")
        self.assertIn("Domain registration", signal.detail)


class TestRegistryCostBlock(unittest.TestCase):
    def test_floor_is_optional_and_typed(self):
        self.assertIsNone(Project({"name": "a", "status": "active"})
                          .expected_floor_monthly)
        self.assertEqual(
            Project({"name": "a", "status": "active",
                     "cost": {"expected_floor_monthly": 6.5}})
            .expected_floor_monthly, 6.5)


class TestGCPErrorShaping(unittest.TestCase):
    """A failure nobody reads is the same as a failure nobody reported."""

    def test_short_keeps_the_first_line(self):
        from collectors.gcp import _short
        exc = Exception("403 Cloud Asset API has not been used\nmetadata {\n"
                        "  key: 'service'\n}\nlinks { url: '...' }")
        self.assertEqual(_short(exc), "403 Cloud Asset API has not been used")

    def test_short_caps_a_long_single_line(self):
        from collectors.gcp import _short
        self.assertTrue(_short(Exception("x" * 500)).endswith("..."))
        self.assertLessEqual(len(_short(Exception("x" * 500))), 243)


class TestAcceptedCVEsStayVisible(unittest.TestCase):
    """Dismissing an alert must not make the decision invisible.

    A repo that consciously accepted three advisories reads, through
    `state=open` alone, exactly like a repo that never had any.
    """

    def collect(self, dismissed):
        import collectors.github as gh
        from collectors.base import CollectorResult
        original = gh._gh
        gh._gh = lambda path: dismissed if "dismissed" in path else []
        try:
            c = gh.GitHubCollector({"projects": [], "index": {}})
            result = CollectorResult()
            project = {"name": "alpha"}
            c._dismissed_signals(project, "owner/alpha", result)
            return project, result.signals
        finally:
            gh._gh = original

    def test_an_accepted_cve_is_reported_as_info(self):
        project, signals = self.collect([{
            "dependency": {"package": {"name": "uuid"}},
            "dismissed_reason": "not_used",
            "dismissed_comment": "Not imported anywhere in the code.",
        }])
        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0].kind, "cve_accepted")
        self.assertEqual(signals[0].severity, "info")
        self.assertIn("uuid", signals[0].title)
        self.assertIn("not_used", signals[0].title)
        self.assertEqual(project["dismissed_cves"], 1)

    def test_a_dismissal_without_a_reason_says_so(self):
        _, signals = self.collect([{
            "dependency": {"package": {"name": "qs"}},
            "dismissed_reason": None, "dismissed_comment": "",
        }])
        self.assertIn("no reason recorded", signals[0].title)
        self.assertIn("oversight", signals[0].detail)

    def test_nothing_dismissed_is_silent(self):
        _, signals = self.collect([])
        self.assertEqual(signals, [])


class TestSchedulerVisibility(unittest.TestCase):
    """The scheduled run cannot report its own death; the heartbeat can."""

    def signals(self, plist_exists, beat):
        import collectors.local_env as le
        from collectors.base import CollectorResult
        import json as _json, tempfile, os as _os

        saved = (le.AGENT_PLIST, le.HEARTBEAT)
        tmp = tempfile.mkdtemp()
        try:
            plist = _os.path.join(tmp, "agent.plist")
            if plist_exists:
                open(plist, "w").write("x")
            hb = _os.path.join(tmp, "last_run.json")
            if beat is not None:
                open(hb, "w").write(beat if isinstance(beat, str)
                                    else _json.dumps(beat))
            le.AGENT_PLIST, le.HEARTBEAT = plist, hb
            result = CollectorResult()
            le.LocalEnvCollector({})._schedule_signals(result)
            return {s.kind: s for s in result.signals}
        finally:
            le.AGENT_PLIST, le.HEARTBEAT = saved

    def test_no_agent_is_info_not_alarm(self):
        s = self.signals(False, None)
        self.assertIn("run_not_scheduled", s)
        self.assertEqual(s["run_not_scheduled"].severity, "info")

    def test_agent_installed_but_never_ran(self):
        self.assertIn("run_never_ran", self.signals(True, None))

    def test_a_failed_run_is_high_and_names_the_step(self):
        s = self.signals(True, {"status": "failed", "step": "git",
                                "message": "push fallito"})
        self.assertEqual(s["run_failed"].severity, "high")
        self.assertIn("git", s["run_failed"].detail)
        self.assertIn("push fallito", s["run_failed"].detail)

    def test_a_fresh_successful_run_is_silent(self):
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self.assertEqual(self.signals(True, {"status": "ok", "finished_at": now}), {})

    def test_a_stale_successful_run_is_reported(self):
        old = (datetime.datetime.now(datetime.timezone.utc)
               - datetime.timedelta(hours=100)).isoformat()
        s = self.signals(True, {"status": "ok", "finished_at": old})
        self.assertIn("run_stale", s)
        self.assertGreater(s["run_stale"].value, 48)

    def test_unreadable_heartbeat_does_not_crash(self):
        self.assertIn("run_heartbeat_unreadable", self.signals(True, "{ not json"))


class TestCriticalCVEListingIsHonest(unittest.TestCase):
    """A truncated list that looks complete is the bug this tool is about.

    The cap once hid a Next.js RCE behind four handlebars advisories and
    said nothing. Now it announces itself.
    """

    def collect(self, count):
        import collectors.github as gh
        from collectors.base import CollectorResult
        alerts = [{"security_advisory": {"summary": "s%d" % i, "severity": "critical"},
                   "dependency": {"package": {"name": "pkg%d" % i}},
                   "html_url": "u"} for i in range(count)]
        original = gh._gh
        gh._gh = lambda path: [] if "dismissed" in path or "severity=high" in path else alerts
        try:
            c = gh.GitHubCollector({"projects": [], "index": {}})
            result = CollectorResult()
            project = {"name": "alpha"}
            c._cve_signals(project, "owner/alpha", result)
            return project, result.signals
        finally:
            gh._gh = original

    def test_under_the_cap_lists_everything_and_stays_quiet(self):
        import collectors.github as gh
        project, signals = self.collect(3)
        self.assertEqual(len([s for s in signals if s.kind == "critical_cve"]), 3)
        self.assertEqual([s for s in signals if s.kind == "critical_cve_truncated"], [])
        self.assertEqual(project["critical_cves"], 3)

    def test_over_the_cap_says_how_many_are_hidden(self):
        import collectors.github as gh
        over = gh.CVE_LIST_CAP + 4
        project, signals = self.collect(over)
        listed = [s for s in signals if s.kind == "critical_cve"]
        self.assertEqual(len(listed), gh.CVE_LIST_CAP)
        trunc = [s for s in signals if s.kind == "critical_cve_truncated"]
        self.assertEqual(len(trunc), 1)
        self.assertEqual(trunc[0].severity, "critical")
        self.assertEqual(trunc[0].value, 4)
        self.assertIn(str(over), trunc[0].detail)
        # The true total must survive even when the listing does not.
        self.assertEqual(project["critical_cves"], over)


class TestHighRuntimeCves(unittest.TestCase):
    def collect(self, high, critical=()):
        import collectors.github as gh
        from collectors.base import CollectorResult

        def fake(path):
            if "dismissed" in path:
                return []
            return high if "severity=high" in path else list(critical)
        original = gh._gh
        gh._gh = fake
        try:
            result = CollectorResult()
            project = {"name": "alpha"}
            gh.GitHubCollector({"projects": [], "index": {}})._cve_signals(
                project, "owner/alpha", result)
            return project, result
        finally:
            gh._gh = original

    @staticmethod
    def alert(ghsa, pkg="zod"):
        return {"security_advisory": {"ghsa_id": ghsa, "summary": "s"},
                "dependency": {"package": {"name": pkg}}, "html_url": "u"}

    def test_fires_as_high(self):
        project, result = self.collect([self.alert("GHSA-1")])
        self.assertEqual([(s.kind, s.severity) for s in result.signals],
                         [("high_runtime_cve", "high")])
        self.assertEqual(project["high_runtime_cves"], 1)

    def test_same_advisory_in_two_manifests_counts_once(self):
        _, result = self.collect([self.alert("GHSA-1"), self.alert("GHSA-1")])
        self.assertEqual(len(result.signals), 1)

    def test_two_advisories_on_one_package_keep_distinct_ids(self):
        # With the package alone in the title, the second would never be news.
        _, result = self.collect([self.alert("GHSA-1"), self.alert("GHSA-2")])
        self.assertEqual(len({s.id for s in result.signals}), 2)

    def test_critical_id_names_the_advisory_too(self):
        _, result = self.collect([], [self.alert("GHSA-9", "next")])
        self.assertIn("GHSA-9", result.signals[0].id)

    def test_unreadable_high_list_is_an_error_not_a_zero(self):
        _, result = self.collect(None)
        self.assertEqual(result.signals, [])
        self.assertEqual(len(result.errors), 1)


class TestGCPSkipsArchivedProjects(unittest.TestCase):
    """An archived project is deliberately dead; findings on it are noise."""

    def projects_scanned(self, status):
        from collectors.gcp import GCPCollector
        from core.registry import Project
        seen = {}
        c = GCPCollector({"projects": [
            Project({"name": "alpha", "status": status,
                     "cloud": {"gcp_projects": ["gcp-alpha"]}})], "index": {}})
        c._collect_inventory = lambda ps, r: seen.setdefault("inv", list(ps))
        c._collect_costs = lambda r: None
        c.collect()
        return seen.get("inv", [])

    def test_active_project_is_scanned(self):
        self.assertEqual(self.projects_scanned("active"), ["gcp-alpha"])

    def test_archived_project_is_not(self):
        self.assertEqual(self.projects_scanned("archived"), [])
