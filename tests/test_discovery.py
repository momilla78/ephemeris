"""Tests for discovery: the collector that looks for what the registry misses.

Each signal is checked both ways - it fires on something unregistered and stays
quiet on something registered - because a check that never fires and a check
that always fires look identical until the day they matter.
"""

import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from collectors.base import CollectorResult  # noqa: E402
from collectors.discovery import (  # noqa: E402
    DiscoveryCollector, repo_from_remote, unregistered)


class TestRepoFromRemote(unittest.TestCase):
    def test_https(self):
        self.assertEqual(repo_from_remote("https://github.com/example-org/ephemeris.git"),
                         "example-org/ephemeris")

    def test_https_without_suffix(self):
        self.assertEqual(repo_from_remote("https://github.com/example-org/harbor-vpn\n"),
                         "example-org/harbor-vpn")

    def test_credentials_in_url_are_ignored(self):
        # A remote with a token embedded, the shape a leaked credential takes.
        self.assertEqual(
            repo_from_remote("https://someone:gho_x@github.com/example-org/northwind-shop.git"),
            "example-org/northwind-shop")

    def test_ssh(self):
        self.assertEqual(repo_from_remote("git@github.com:example-org/Atlas_Ingest.git"),
                         "example-org/Atlas_Ingest")

    def test_not_github(self):
        self.assertIsNone(repo_from_remote("https://gitlab.com/someone/thing.git"))
        self.assertIsNone(repo_from_remote(""))


class TestUnregistered(unittest.TestCase):
    def test_case_blind(self):
        # GitHub names are case-insensitive; the registry is written by hand.
        known = {"example-org/lumennotes"}
        self.assertEqual(unregistered(["example-org/LumenNotes"], known), [])

    def test_reports_only_the_missing(self):
        known = {"example-org/ephemeris"}
        self.assertEqual(
            unregistered(["example-org/Ephemeris", "example-org/NewThing"], known),
            ["example-org/NewThing"])


def _git_checkout(root, name, origin=None):
    path = os.path.join(root, name)
    os.makedirs(path)
    subprocess.run(["git", "init", "-q", path], check=True)
    if origin:
        subprocess.run(["git", "-C", path, "remote", "add", "origin", origin], check=True)
    return path


class TestLocalCheckouts(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.collector = DiscoveryCollector({"projects": [], "rules": {}})

    def kinds(self, known):
        result = CollectorResult()
        self.collector._local(result, known, [self.root])
        return sorted(s.kind for s in result.signals)

    def test_registered_checkout_is_silent_even_with_another_folder_name(self):
        # Folder names and repo names differ in practice (Harbor_VPN vs harbor-vpn).
        _git_checkout(self.root, "Harbor_VPN", "https://github.com/example-org/harbor-vpn.git")
        self.assertEqual(self.kinds({"example-org/harbor-vpn"}), [])

    def test_unregistered_checkout_fires(self):
        _git_checkout(self.root, "NewIdea", "https://github.com/example-org/new-idea.git")
        self.assertEqual(self.kinds({"example-org/harbor-vpn"}), ["unregistered_checkout"])

    def test_folder_without_git_fires(self):
        os.makedirs(os.path.join(self.root, "Idea"))
        self.assertEqual(self.kinds(set()), ["checkout_without_git"])

    def test_repo_without_origin_fires(self):
        _git_checkout(self.root, "LocalOnly")
        self.assertEqual(self.kinds(set()), ["unregistered_checkout"])

    def test_hidden_entries_and_files_are_ignored(self):
        os.makedirs(os.path.join(self.root, ".venv"))
        open(os.path.join(self.root, "notes.txt"), "w").close()
        self.assertEqual(self.kinds(set()), [])

    def test_missing_root_is_blind_not_empty(self):
        result = CollectorResult()
        self.collector._local(result, set(), [os.path.join(self.root, "nope")])
        self.assertEqual([s.kind for s in result.signals], ["discovery_blind"])


if __name__ == "__main__":
    unittest.main()
