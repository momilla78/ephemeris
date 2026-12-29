"""core/registry.py: the links between projects that the dashboard's map shows."""

import unittest

from core.registry import Project, check_uses


def projects(uses):
    return [Project(name="a", status="active", uses=uses), Project(name="b", status="active")]


class UsesTest(unittest.TestCase):
    def test_valid_or_absent(self):
        check_uses(projects([{"project": "b", "what": "data"}]))
        check_uses(projects(None))

    def test_unknown_self_or_unexplained_links_are_refused(self):
        for link in ({"project": "gone", "what": "data"}, {"project": "a", "what": "data"},
                     {"project": "b"}, "b"):
            with self.subTest(link=link), self.assertRaises(ValueError):
                check_uses(projects([link]))


if __name__ == "__main__":
    unittest.main()
