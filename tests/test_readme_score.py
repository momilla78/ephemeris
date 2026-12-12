"""Tests for the README scorer, which mirrors the documentation rubric."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.readme_score import MAX_SCORE, PASS_SCORE, score_readme  # noqa: E402

COMPLETE = """# Project

This is a tool that provides things. Usage: run `npm start`.
Install dependencies with npm install. Config lives in .env.
Deploy to aws with docker. Architecture: the stack is node.
Testing with jest. Known issues and todo below. See the changelog.
"""


class TestScoreReadme(unittest.TestCase):
    def test_missing_readme_scores_zero(self):
        result = score_readme("")
        self.assertEqual(result["score"], 0)
        self.assertFalse(result["passing"])
        self.assertIn("README.md missing", result["missing"])

    def test_missing_readme_still_credits_env_example(self):
        self.assertEqual(score_readme("", has_env_example=True)["score"], 10)

    def test_complete_readme_scores_full(self):
        result = score_readme(COMPLETE, has_env_example=True)
        self.assertEqual(result["score"], MAX_SCORE)
        self.assertTrue(result["passing"])
        self.assertEqual(result["missing"], [])

    def test_missing_heading_is_reported(self):
        result = score_readme(COMPLETE.replace("# Project", "Project"),
                              has_env_example=True)
        self.assertIn("No title (# heading)", result["missing"])
        self.assertEqual(result["score"], MAX_SCORE - 10)

    def test_env_example_worth_ten_points(self):
        with_env = score_readme(COMPLETE, has_env_example=True)["score"]
        without = score_readme(COMPLETE, has_env_example=False)["score"]
        self.assertEqual(with_env - without, 10)

    def test_threshold_boundary(self):
        # A bare title plus one criterion sits below the 70 point threshold.
        result = score_readme("# Title\nThis is a tool.")
        self.assertLess(result["score"], PASS_SCORE)
        self.assertFalse(result["passing"])

    def test_italian_known_limits_section_counts(self):
        """A section headed "Limiti noti" is the same criterion as "Known
        issues"; the English-only list used to miss it."""
        base = "# T\nThis is a tool.\n"
        self.assertLess(score_readme(base)["score"],
                        score_readme(base + "\n## Limiti noti\nnessuno\n")["score"])

    def test_matching_is_case_insensitive(self):
        self.assertEqual(score_readme(COMPLETE.upper().replace("# PROJECT", "# Project"),
                                      has_env_example=True)["score"], MAX_SCORE)


if __name__ == "__main__":
    unittest.main()
