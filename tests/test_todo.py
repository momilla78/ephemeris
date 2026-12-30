import os
import tempfile
import unittest

from artifact.build import load_todo

HEAD = ("# To do\n\n## Open now (updated 2026-12-22)\n\nText.\n\n"
        "| Priority | Project | What | Who | When |\n|---|---|---|---|---|\n")


def load(text):
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "TODO.md")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return load_todo(path)


class TodoTest(unittest.TestCase):
    def test_committed_table_loads(self):
        todo = load_todo()
        self.assertIsNone(todo["error"])

    def test_most_urgent_first_and_table_order_kept_within_a_priority(self):
        todo = load(HEAD + "| low | A | a | x | y |\n| high | B | b | x | y |\n"
                    "| low | C | c | x | y |\n\n## Notes\n\n| not | part | of | the | list |\n")
        self.assertIsNone(todo["error"])
        self.assertEqual([i["project"] for i in todo["items"]], ["B", "A", "C"])
        self.assertEqual(todo["updated"], "2026-12-22")

    def test_empty_table_is_not_an_error(self):
        self.assertEqual(load(HEAD)["items"], [])
        self.assertIsNone(load(HEAD)["error"])

    def test_malformed_row_hides_the_list_and_names_the_line(self):
        for row in ("| urgent | A | a | x | y |", "| high | A | a | x |", "| high | A |  | x | y |",
                    "| high | A | a `b | c` | x | y |"):
            todo = load(HEAD + "| high | B | b | x | y |\n" + row + "\n")
            self.assertEqual(todo["items"], [], row)
            self.assertIn("line 10", todo["error"])

    def test_a_row_without_the_first_pipe_or_a_missing_separator_is_not_lost(self):
        todo = load(HEAD + "| high | B | b | x | y |\nlow | A | a | x | y\n")
        self.assertEqual([i["project"] for i in todo["items"]], ["B", "A"])
        self.assertTrue(load(HEAD.replace("|---|---|---|---|---|\n", "")
                             + "| high | B | b | x | y |\n| low | A | a | x | y |\n")["error"])

    def test_missing_file_heading_or_columns_report_instead_of_raising(self):
        self.assertTrue(load_todo("/nonexistent/TODO.md")["error"])
        self.assertTrue(load("# To do\n")["error"])
        self.assertTrue(load(HEAD.replace("| Who ", ""))["error"])


if __name__ == "__main__":
    unittest.main()
