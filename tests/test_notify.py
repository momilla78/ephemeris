"""Tests for the Slack notifier.

An alert that repeats every morning gets muted, and one that quietly stops is
worse than none, so both directions are checked: what must be sent, and what
must not be.
"""

import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import notify  # noqa: E402
from core.models import SEVERITIES  # noqa: E402

NOW = datetime(2026, 11, 4, 8, 30, tzinfo=timezone.utc)  # a Wednesday
CONFIG = {"severities": ["critical", "high"], "also_kinds": ["unregistered_repo"],
          "remind_after_days": 7, "digest_weekday": 0}
WEBHOOK = "https://hooks.slack.com/services/T/B/x"


def signal(sid="a", severity="critical", title="Critical CVE in next"):
    return {"id": sid, "severity": severity, "project": "alpha", "title": title,
            "url": "https://github.com/o/r/security/dependabot/1"}


class Base(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "notified.json")
        self.messages = []
        # The digest has its own tests: keep it out of the others.
        notify.save_state({"last_digest": NOW.date().isoformat()}, self.path)

    def run_notify(self, signals, now=NOW, errors=None, sender=None):
        snapshot = {"signals": signals, "errors": errors or [],
                    "projects": [{"name": "alpha", "status": "dormant"}]}
        return notify.notify_signals(
            snapshot, CONFIG, WEBHOOK, SEVERITIES, self.path, now,
            sender or (lambda url, text: self.messages.append(text)))


class TestWhatGetsSent(Base):
    def test_new_critical_is_sent_with_project_status(self):
        self.run_notify([signal()])
        self.assertEqual(len(self.messages), 1)
        self.assertIn("alpha (dormant)", self.messages[0])

    def test_same_finding_is_not_repeated_next_day(self):
        self.run_notify([signal()])
        self.run_notify([signal()], NOW + timedelta(days=1))
        self.assertEqual(len(self.messages), 1)

    def test_open_finding_comes_back_after_the_reminder_window(self):
        self.run_notify([signal()])
        self.run_notify([signal()], NOW + timedelta(days=7))
        # A week later the digest is due as well, so look for the reminder itself.
        self.assertEqual(len([m for m in self.messages if "Still open" in m]), 1)

    def test_lower_severities_stay_on_the_dashboard(self):
        self.run_notify([signal(severity="medium"), signal("b", severity="info")])
        self.assertEqual(self.messages, [])

    def test_resolved_finding_that_returns_is_news_again(self):
        self.run_notify([signal()])
        self.run_notify([], NOW + timedelta(days=1))
        self.run_notify([signal()], NOW + timedelta(days=2))
        self.assertEqual(len(self.messages), 2)
        self.assertIn(" new*", self.messages[1])

    def test_collector_error_does_not_make_a_finding_look_resolved(self):
        self.run_notify([signal()])
        self.run_notify([], NOW + timedelta(days=1), errors=["github: down"])
        self.run_notify([signal()], NOW + timedelta(days=2))
        self.assertEqual(len([m for m in self.messages if "CVE" in m]), 1)

    def test_listed_kind_is_sent_even_below_the_severity_threshold(self):
        self.run_notify([dict(signal(severity="medium"), kind="unregistered_repo")])
        self.assertEqual(len(self.messages), 1)

    def test_collection_errors_are_sent_by_count_never_by_text(self):
        leak = "cost_ledger: URLError: https://d.example/data.json?key=abc"
        self.run_notify([], errors=[leak, "github: down"])
        self.assertIn("2 collection errors", self.messages[0])
        self.assertNotIn("key=abc", self.messages[0])

    def test_collection_errors_are_not_repeated_every_morning(self):
        self.run_notify([], errors=["x"])
        self.run_notify([], NOW + timedelta(days=1), errors=["x", "y"])
        self.assertEqual(len(self.messages), 1)

    def test_collection_errors_that_return_later_are_news(self):
        self.run_notify([], errors=["x"])
        self.run_notify([], NOW + timedelta(days=1))
        self.run_notify([], NOW + timedelta(days=2), errors=["x"])
        self.assertEqual(len(self.messages), 2)

    def test_long_list_says_how_many_it_hides(self):
        many = [signal(str(i)) for i in range(notify.LIST_CAP + 3)]
        self.run_notify(many)
        self.assertIn("and 3 more", self.messages[0])


class TestFailure(Base):
    def failing(self, url, text):
        raise notify.NotifyError("Slack answered HTTP 500")

    def test_failed_send_is_retried_next_run(self):
        with self.assertRaises(notify.NotifyError):
            self.run_notify([signal()], sender=self.failing)
        self.run_notify([signal()], NOW + timedelta(days=1))
        self.assertEqual(len(self.messages), 1)

    def test_failed_send_is_recorded_then_cleared(self):
        with self.assertRaises(notify.NotifyError):
            self.run_notify([signal()], sender=self.failing)
        self.assertIn("500", notify.load_state(self.path)["last_error"]["message"])
        self.run_notify([signal()], NOW + timedelta(days=1))
        self.assertNotIn("last_error", notify.load_state(self.path))

    def test_no_webhook_sends_nothing_and_says_so(self):
        out = notify.notify_signals({"signals": [signal()]}, CONFIG, "", SEVERITIES,
                                    self.path, NOW, self.failing)
        self.assertIn("not configured", out)

    def test_corrupt_state_resends_rather_than_crashing(self):
        with open(self.path, "w") as fh:
            fh.write("{not json")
        self.assertEqual(notify.load_state(self.path), {})


class TestSend(unittest.TestCase):
    def test_refuses_anything_but_a_slack_webhook(self):
        with self.assertRaises(notify.NotifyError) as ctx:
            notify.send("https://evil.example/services/T/B/x", "hello")
        self.assertNotIn("evil", str(ctx.exception))

    def test_error_never_contains_the_webhook(self):
        def boom(request, timeout):
            raise notify.urllib.error.URLError("no route to " + request.full_url)
        original = notify.urllib.request.urlopen
        notify.urllib.request.urlopen = boom
        try:
            with self.assertRaises(notify.NotifyError) as ctx:
                notify.send(WEBHOOK, "hello")
        finally:
            notify.urllib.request.urlopen = original
        self.assertNotIn("hooks.slack.com", str(ctx.exception))
        self.assertIsNone(ctx.exception.__cause__)
        self.assertTrue(ctx.exception.__suppress_context__)


class TestEscaping(unittest.TestCase):
    def test_untrusted_title_cannot_inject_links_or_mentions(self):
        line = notify.render_alert(
            [signal(title="x <!channel> <https://evil.example|click here> & co")], [], {})
        self.assertNotIn("<!channel>", line)
        self.assertNotIn("<https://evil.example", line)
        self.assertIn("&lt;!channel&gt;", line)
        self.assertIn("&amp;", line)

    def test_odd_url_is_dropped_instead_of_breaking_the_link(self):
        bad = dict(signal(), url="https://x.example/a|<!channel>")
        self.assertNotIn("x.example", notify.render_alert([bad], [], {}))


class TestDigest(unittest.TestCase):
    MONDAY = date(2026, 11, 2)

    def test_first_ever_run_sends_it(self):
        self.assertTrue(notify.digest_due(None, self.MONDAY + timedelta(days=2), 0))

    def test_due_on_the_chosen_weekday_once(self):
        self.assertTrue(notify.digest_due("2026-10-26", self.MONDAY, 0))
        self.assertFalse(notify.digest_due(self.MONDAY.isoformat(), self.MONDAY, 0))

    def test_not_due_midweek(self):
        self.assertFalse(notify.digest_due("2026-11-02", self.MONDAY + timedelta(days=2), 0))

    def test_catches_up_when_the_mac_was_off_on_monday(self):
        self.assertTrue(notify.digest_due("2026-10-26", self.MONDAY + timedelta(days=1), 0))

    def test_counts_and_admits_missing_data(self):
        text = notify.render_digest(
            {"signals": [signal(), signal("b", severity="info")], "errors": ["x"]}, SEVERITIES)
        self.assertIn("1 critical, 1 info", text)
        self.assertIn("data incomplete", text)

    def test_zero_is_stated(self):
        self.assertIn("none", notify.render_digest({"signals": []}, SEVERITIES))


class TestStateFile(Base):
    def test_is_valid_json_and_holds_no_webhook(self):
        self.run_notify([signal()])
        with open(self.path) as fh:
            raw = fh.read()
        json.loads(raw)
        self.assertNotIn("hooks.slack.com", raw)


if __name__ == "__main__":
    unittest.main()
