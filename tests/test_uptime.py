"""Tests for the uptime collector.

The failure worth fearing here runs both ways: a dead site nobody hears about,
and a Mac with no Wi-Fi paging someone about a site that is fine.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from collectors import uptime  # noqa: E402

SITE = "https://site.example"
CANARY = "https://canary.example"
CFG = {"canary_url": CANARY, "cert_warn_days": 21, "domain_warn_days": 25}


class Base(unittest.TestCase):
    def setUp(self):
        self.saved = (uptime._fetch, uptime._cert_days, uptime._domain_days,
                      uptime.RETRY_DELAY_SECONDS)
        uptime.RETRY_DELAY_SECONDS = 0
        self.answers = {SITE: (200, ""), CANARY: (200, "")}
        self.calls = []

        def fetch(url):
            self.calls.append(url)
            return self.answers[url]
        uptime._fetch = fetch
        uptime._cert_days = lambda host: 80.0
        uptime._domain_days = lambda domain: 200.0

    def tearDown(self):
        (uptime._fetch, uptime._cert_days, uptime._domain_days,
         uptime.RETRY_DELAY_SECONDS) = self.saved

    def signals(self, status="production"):
        collector = uptime.UptimeCollector({
            "rules": {"uptime": CFG},
            "projects": [{"name": "alpha", "status": status,
                          "monitor": {"urls": [SITE], "domains": ["site.example"]}}],
        })
        return collector.collect().signals

    def kinds(self, **kwargs):
        return [(s.kind, s.severity) for s in self.signals(**kwargs)]


class TestSite(Base):
    def test_healthy_site_is_silent(self):
        self.assertEqual(self.kinds(), [])

    def test_server_error_is_down(self):
        self.answers[SITE] = (503, "")
        self.assertEqual(self.kinds(), [("site_down", "critical")])

    def test_no_answer_with_network_up_is_down(self):
        self.answers[SITE] = (None, "URLError")
        self.assertEqual(self.kinds(), [("site_down", "critical")])

    def test_no_network_is_blind_not_down(self):
        self.answers[SITE] = (None, "gaierror")
        self.answers[CANARY] = (None, "gaierror")
        self.assertEqual(self.kinds(), [("uptime_blind", "medium")])

    def test_blip_is_retried_and_stays_silent(self):
        replies = [(None, "timeout"), (200, "")]
        uptime._fetch = lambda url: replies.pop(0)
        self.assertEqual(self.kinds(), [])

    def test_gives_up_only_after_every_attempt(self):
        self.answers[SITE] = (503, "")
        self.signals()
        self.assertEqual(self.calls.count(SITE), uptime.ATTEMPTS)

    def test_archived_project_is_not_watched(self):
        self.answers[SITE] = (503, "")
        self.assertEqual(self.kinds(status="archived"), [])


class TestExpiry(Base):
    def test_certificate_close_to_expiry_fires(self):
        uptime._cert_days = lambda host: 10.0
        self.assertEqual(self.kinds(), [("cert_expiring", "high")])

    def test_unreadable_certificate_is_blind_not_fine(self):
        def broken(host):
            raise OSError("reset")
        uptime._cert_days = broken
        self.assertEqual(self.kinds(), [("uptime_blind", "medium")])

    def test_certificate_not_checked_when_site_is_down(self):
        self.answers[SITE] = (503, "")
        uptime._cert_days = lambda host: 1.0
        self.assertEqual(self.kinds(), [("site_down", "critical")])

    def test_domain_close_to_expiry_fires(self):
        uptime._domain_days = lambda domain: 20.0
        self.assertEqual(self.kinds(), [("domain_expiring", "high")])

    def test_unreadable_domain_record_is_blind_not_fine(self):
        def broken(domain):
            raise ValueError("no expiration event")
        uptime._domain_days = broken
        self.assertEqual(self.kinds(), [("uptime_blind", "medium")])


if __name__ == "__main__":
    unittest.main()
