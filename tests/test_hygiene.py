"""Repository hygiene, against real throwaway git repositories."""

import os
import shlex
import subprocess
import tempfile
import unittest

from collectors.hygiene import (HygieneCollector, credential_in_url,
                                is_sensitive_name)
from core.registry import Project


def git(path, *args):
    subprocess.run(["git", "-C", path, *args], check=True, capture_output=True)


def write(root, rel, text="x"):
    full = os.path.join(root, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w") as fh:
        fh.write(text)


class TestPureChecks(unittest.TestCase):
    def test_credentials_in_urls(self):
        self.assertTrue(credential_in_url("https://user:pass@git.example.com/o/r.git"))
        self.assertTrue(credential_in_url("https://gho_abc123@git.example.com/o/r.git"))
        self.assertFalse(credential_in_url("https://github.com/o/r.git"))
        self.assertFalse(credential_in_url("git@github.com:o/r.git"))
        self.assertFalse(credential_in_url("ssh://git@github.com/o/r.git"))

    def test_reserved_names_match_any_component(self):
        for name in (".env", "a/.env.local", "x.pem", "keys/id.key", "password-reset/route.ts",
                     "src/Secrets.ts"):
            self.assertTrue(is_sensitive_name(name), name)
        for name in (".env.example", "src/main.py", "credential-reset/route.ts"):
            self.assertFalse(is_sensitive_name(name), name)


class TestHygieneCollector(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = os.path.join(self.tmp.name, "Proj")
        os.makedirs(self.repo)
        git(self.repo, "init", "-q")
        git(self.repo, "remote", "add", "origin", "https://github.com/me/proj.git")

    def run_collector(self):
        projects = [Project({"name": "proj", "status": "active", "repo": "me/proj"})]
        ctx = {"projects": projects,
               "rules": {"discovery": {"local_roots": [self.tmp.name]}}}
        return HygieneCollector(ctx).run().signals

    def test_clean_repo_is_quiet(self):
        write(self.repo, ".gitignore", ".env\nnode_modules\n")
        write(self.repo, ".env", "TOKEN=1")
        write(self.repo, "node_modules/lib/index.js")
        git(self.repo, "add", ".gitignore")
        self.assertEqual(self.run_collector(), [])

    def test_credential_in_remote_is_reported_without_the_secret(self):
        git(self.repo, "remote", "add", "leaky", "https://me:hunter2@git.example.com/me/proj.git")
        found = self.run_collector()
        self.assertEqual([(s.kind, s.project) for s in found], [("remote_credential", "proj")])
        text = " ".join([found[0].title, found[0].detail])
        self.assertNotIn("hunter2", text)
        self.assertIn("leaky", found[0].detail)

    def test_missing_pre_commit_hook_is_reported_until_installed(self):
        check = os.path.join(self.repo, "scripts", "check-not-ignored.sh")
        write(self.repo, "scripts/check-not-ignored.sh", "#!/bin/sh\n")
        os.chmod(check, 0o755)
        self.assertEqual([s.kind for s in self.run_collector()], ["pre_commit_missing"])
        installer = os.path.join(os.path.dirname(__file__), "..", "scripts", "install_pre_commit.sh")
        subprocess.run([installer, self.repo], check=True, capture_output=True)
        self.assertEqual(self.run_collector(), [])
        git(self.repo, "config", "core.hooksPath", ".githooks")  # hides .git/hooks
        self.assertEqual([s.kind for s in self.run_collector()], ["pre_commit_missing"])

    def test_tracked_sensitive_file_is_reported(self):
        write(self.repo, "deploy/server.pem")
        git(self.repo, "add", "deploy/server.pem")
        found = self.run_collector()
        self.assertEqual([s.kind for s in found], ["tracked_sensitive_file"])
        self.assertIn("deploy/server.pem", found[0].title)

    def test_suggested_command_quotes_a_hostile_file_name(self):
        name = "x'$(touch pwned)'.key"
        write(self.repo, name)
        git(self.repo, "add", "--", name)
        found = self.run_collector()
        words = shlex.split(found[0].action.split("#")[0])
        self.assertEqual(words[-1], name)  # one argument, nothing executed

    def test_source_swallowed_by_a_reserved_pattern_is_a_collision(self):
        write(self.repo, ".gitignore", "*password*\n")
        write(self.repo, "password-reset/route.ts")
        found = self.run_collector()
        self.assertEqual([s.kind for s in found], ["gitignore_collision"])
        self.assertIn("password-reset/", found[0].title)

    def test_a_real_secret_ignored_on_purpose_is_not_a_collision(self):
        write(self.repo, ".gitignore", "*.pem\n.env\n")
        write(self.repo, "server.pem")
        write(self.repo, ".env")
        self.assertEqual(self.run_collector(), [])

    def test_folder_without_git_is_skipped(self):
        os.makedirs(os.path.join(self.tmp.name, "plain"))
        self.assertEqual(self.run_collector(), [])


class TestPublicCopySync(unittest.TestCase):
    """The original is a real repository; the copy only needs its registry entry,
    plus a checkout when the followed paths are left to the default."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.orig = os.path.join(self.tmp.name, "lantern-core")
        os.makedirs(self.orig)
        git(self.orig, "init", "-q")
        git(self.orig, "remote", "add", "origin",
            "https://github.com/example-org/lantern-core.git")
        self.commit(self.orig, "src/app.py", "first")
        self.base = self.head(self.orig)

    def commit(self, repo, rel, message):
        write(repo, rel, message)
        git(repo, "add", "--", rel)
        git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com",
            "commit", "-q", "-m", message)

    @staticmethod
    def head(repo):
        return subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], check=True,
                              capture_output=True, text=True).stdout.strip()

    def run_collector(self, **copy_fields):
        copy = {"name": "lantern", "status": "active", "repo": "example-org/lantern",
                "public_copy_of": "lantern-core", **copy_fields}
        projects = [Project({"name": "lantern-core", "status": "active",
                             "repo": "example-org/lantern-core"}),
                    Project(copy)]
        ctx = {"projects": projects,
               "rules": {"discovery": {"local_roots": [self.tmp.name]}}}
        return [s for s in HygieneCollector(ctx).run().signals
                if s.kind == "public_copy_behind"]

    def test_aligned_copy_is_quiet(self):
        self.assertEqual(self.run_collector(synced_from=self.base, sync_paths=["src"]), [])

    def test_commits_on_followed_paths_are_reported(self):
        self.commit(self.orig, "src/app.py", "second")
        self.commit(self.orig, "src/lib.py", "third")
        found = self.run_collector(synced_from=self.base, sync_paths=["src"])
        self.assertEqual([(s.project, s.severity) for s in found], [("lantern", "low")])
        self.assertIn("2 commit(s)", found[0].detail)
        self.assertNotIn("2", found[0].title)  # the title is part of the signal id

    def test_commits_elsewhere_do_not_count(self):
        self.commit(self.orig, "data/snapshot.json", "daily snapshot")
        self.assertEqual(self.run_collector(synced_from=self.base, sync_paths=["src"]), [])

    def test_default_paths_are_those_both_checkouts_share(self):
        copy = os.path.join(self.tmp.name, "lantern")
        os.makedirs(copy)
        git(copy, "init", "-q")
        git(copy, "remote", "add", "origin", "https://github.com/example-org/lantern.git")
        self.commit(copy, "src/app.py", "published")
        self.commit(self.orig, "notes/private.md", "not in the copy")
        self.assertEqual(self.run_collector(synced_from=self.base), [])
        self.commit(self.orig, "src/app.py", "in the copy")
        self.assertEqual(len(self.run_collector(synced_from=self.base)), 1)

    def test_missing_or_unknown_synced_from_is_reported(self):
        self.assertIn("Unknown which commit", self.run_collector()[0].detail)
        self.assertIn("does not exist", self.run_collector(synced_from="0" * 40)[0].detail)

    def test_missing_checkout_of_the_original_is_reported(self):
        ctx_root = os.path.join(self.tmp.name, "elsewhere")
        os.makedirs(ctx_root)
        copy = Project({"name": "lantern", "status": "active", "repo": "example-org/lantern",
                        "public_copy_of": "lantern-core", "synced_from": self.base})
        ctx = {"projects": [copy], "rules": {"discovery": {"local_roots": [ctx_root]}}}
        signals = HygieneCollector(ctx).run().signals
        self.assertIn("No local checkout", signals[0].detail)


if __name__ == "__main__":
    unittest.main()
