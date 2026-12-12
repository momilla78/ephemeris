"""Tests for the local setup check (alert channel half; the scheduler half
is tested in test_rules.py).

A guard nobody has seen fire is not a guard.
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from collectors import local_env  # noqa: E402
from collectors.local_env import LocalEnvCollector  # noqa: E402


class TestNotifySignals(unittest.TestCase):
    def setUp(self):
        self.state = os.path.join(tempfile.mkdtemp(), "notified.json")
        self._saved = os.environ.get(local_env.WEBHOOK_ENV)
        os.environ[local_env.WEBHOOK_ENV] = "https://hooks.slack.com/services/T/B/x"

    def tearDown(self):
        os.environ.pop(local_env.WEBHOOK_ENV, None)
        if self._saved is not None:
            os.environ[local_env.WEBHOOK_ENV] = self._saved

    def kinds(self):
        from collectors.base import CollectorResult
        result = CollectorResult()
        LocalEnvCollector({})._notify_signals(result, self.state)
        return [(s.kind, s.severity) for s in result.signals]

    def test_working_channel_is_silent(self):
        self.assertEqual(self.kinds(), [])

    def test_missing_webhook_is_flagged(self):
        del os.environ[local_env.WEBHOOK_ENV]
        self.assertEqual(self.kinds(), [("notify_not_configured", "medium")])

    def test_failed_send_is_flagged(self):
        with open(self.state, "w") as fh:
            fh.write('{"last_error": {"message": "Slack answered HTTP 404"}}')
        self.assertEqual(self.kinds(), [("notify_failing", "medium")])


if __name__ == "__main__":
    unittest.main()
