"""Tests for how the GitHub collector reads Dependabot alerts."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from collectors.github import _one_per_advisory  # noqa: E402


def alert(number, ghsa, state="open"):
    return {"number": number, "state": state, "security_advisory": {"ghsa_id": ghsa}}


class TestOnePerAdvisory(unittest.TestCase):
    def test_same_advisory_in_two_manifests_is_one_alert(self):
        found = _one_per_advisory([alert(1, "GHSA-a"), alert(2, "GHSA-a"), alert(3, "GHSA-b")])
        self.assertEqual([a["number"] for a in found], [1, 3])

    def test_fixed_alert_returned_by_the_open_filter_is_dropped(self):
        found = _one_per_advisory([alert(22, "GHSA-a", state="fixed"), alert(18, "GHSA-b")])
        self.assertEqual([a["number"] for a in found], [18])

    def test_alert_without_a_state_is_kept(self):
        # Dropping it would turn a missing field into "nothing open".
        self.assertEqual(len(_one_per_advisory([{"security_advisory": {"ghsa_id": "x"}}])), 1)

    def test_unreadable_answer_is_an_empty_list(self):
        self.assertEqual(_one_per_advisory(None), [])


if __name__ == "__main__":
    unittest.main()
