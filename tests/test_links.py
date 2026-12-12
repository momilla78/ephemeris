import os
import tempfile
import unittest

from artifact.build import load_links


def load(text):
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "links.yaml")
        with open(path, "w") as fh:
            fh.write(text)
        return load_links(path)


class LinksTest(unittest.TestCase):
    def test_committed_file_loads(self):
        groups, error = load_links()
        self.assertIsNone(error)
        for group in groups:
            for link in group["links"]:
                self.assertTrue(link["label"] and link["when"])

    def test_rejects_credential_urls_without_echoing_them(self):
        for url in ("https://x.cloudfront.net/?key=abc123",
                    "https://hooks.slack.com/services/abc123"):
            groups, error = load("- group: g\n  links:\n    - {label: l, url: '%s'}\n" % url)
            self.assertEqual(groups, [])
            self.assertNotIn("abc123", error)

    def test_rejects_non_https(self):
        groups, error = load("- group: g\n  links:\n    - {label: l, url: 'javascript:x'}\n")
        self.assertEqual(groups, [])
        self.assertIn("l", error)

    def test_broken_file_reports_instead_of_raising(self):
        groups, error = load("- group: [\n")
        self.assertEqual(groups, [])
        self.assertTrue(error)
