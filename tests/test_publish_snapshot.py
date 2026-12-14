"""scripts/publish_snapshot.sh against a throwaway repository with a bare remote.

origin is configured as a GitHub URL and rewritten to the bare remote with
url.<path>.insteadOf, so the script sees a GitHub repository while git talks to a
local directory. gh is a stub on PATH that answers as FAKE_GH says.
"""

import os
import subprocess
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "scripts", "publish_snapshot.sh")


def git(cwd, *args):
    return subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True,
                          check=True).stdout.strip()


GITHUB_URL = "https://github.com/example-org/demo-snapshots.git"
FAKE_GH = """#!/bin/sh
# Stub of gh: only `gh api repos/<owner>/<repo> --jq .private` is expected.
[ "$2" = "repos/example-org/demo-snapshots" ] || { echo "unexpected: $*" >&2; exit 3; }
case "$FAKE_GH" in
    private) echo true ;;
    public)  echo false ;;
    *)       echo "error connecting to api.github.com" >&2; exit 1 ;;
esac
"""


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)


class TestPublishSnapshot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.remote = os.path.join(tmp.name, "remote.git")
        self.repo = os.path.join(tmp.name, "repo")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", self.remote], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", self.repo], check=True)
        for key, value in (("user.name", "t"), ("user.email", "t@example.com")):
            git(self.repo, "config", key, value)
        git(self.repo, "remote", "add", "origin", GITHUB_URL)
        git(self.repo, "config", "url.{}.insteadOf".format(self.remote), GITHUB_URL)
        self.bin = os.path.join(tmp.name, "bin")
        write(os.path.join(self.bin, "gh"), FAKE_GH)
        os.chmod(os.path.join(self.bin, "gh"), 0o755)
        write(os.path.join(self.repo, "README.md"), "x\n")
        write(os.path.join(self.repo, "data/snapshots/2026-12-13.json"), "{}\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "start")
        git(self.repo, "push", "-q", "-u", "origin", "main")

    def publish(self, gh="private"):
        env = dict(os.environ, PUBLISH_RETRY_SLEEP="0", FAKE_GH=gh,
                   PATH=self.bin + os.pathsep + os.environ["PATH"])
        return subprocess.run([SCRIPT, self.repo, "Snapshot test"], capture_output=True,
                              text=True, env=env)

    def new_snapshot(self):
        write(os.path.join(self.repo, "data/snapshots/2026-12-14.json"), '{"a": 1}\n')

    def remote_files(self):
        return git(self.remote, "ls-tree", "-r", "--name-only", "main").splitlines()

    def test_snapshot_is_committed_and_pushed(self):
        self.new_snapshot()
        proc = self.publish()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("data/snapshots/2026-12-14.json", self.remote_files())
        self.assertEqual(git(self.remote, "log", "-1", "--format=%s", "main"), "Snapshot test")

    def test_public_repository_is_not_pushed(self):
        self.new_snapshot()
        proc = self.publish(gh="public")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("did not confirm", proc.stdout)
        self.assertNotIn("data/snapshots/2026-12-14.json", self.remote_files())

    def test_gh_error_is_never_a_green_light(self):
        self.new_snapshot()
        proc = self.publish(gh="error")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("did not confirm", proc.stdout)
        self.assertNotIn("data/snapshots/2026-12-14.json", self.remote_files())

    def test_snapshot_skipped_for_privacy_goes_out_on_the_next_run(self):
        self.new_snapshot()
        self.assertEqual(self.publish(gh="error").returncode, 2)
        proc = self.publish(gh="private")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("data/snapshots/2026-12-14.json", self.remote_files())

    def test_staged_work_is_left_alone(self):
        self.new_snapshot()
        write(os.path.join(self.repo, "core/half_done.py"), "x = 1\n")
        git(self.repo, "add", "core/half_done.py")
        proc = self.publish()
        self.assertEqual(proc.returncode, 2)
        self.assertIn("staged", proc.stdout)
        self.assertNotIn("core/half_done.py", self.remote_files())
        self.assertEqual(git(self.repo, "log", "-1", "--format=%s"), "start")
        self.assertIn("core/half_done.py", git(self.repo, "diff", "--cached", "--name-only"))

    def test_other_branch_is_neither_committed_nor_rebased(self):
        git(self.repo, "checkout", "-q", "-b", "feature")
        write(os.path.join(self.repo, "core/feature.py"), "x = 1\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "feature work")
        head = git(self.repo, "rev-parse", "HEAD")
        self.new_snapshot()
        proc = self.publish()
        self.assertEqual(proc.returncode, 2)
        self.assertIn("feature", proc.stdout)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), head)
        self.assertNotIn("data/snapshots/2026-12-14.json", self.remote_files())

    def test_nothing_new_is_ok(self):
        proc = self.publish()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("nothing to push", proc.stdout)

    def test_unstaged_edits_stay_out_of_the_commit(self):
        write(os.path.join(self.repo, "README.md"), "edited, not staged\n")
        self.new_snapshot()
        proc = self.publish()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(git(self.remote, "show", "main:README.md"), "x")
        self.assertEqual(git(self.repo, "status", "--porcelain"), "M README.md")

    def test_remote_ahead_with_dirty_tree_waits(self):
        other = os.path.join(os.path.dirname(self.repo), "other")
        subprocess.run(["git", "clone", "-q", self.remote, other], check=True)
        for key, value in (("user.name", "t"), ("user.email", "t@example.com")):
            git(other, "config", key, value)
        write(os.path.join(other, "registry/x.yaml"), "name: x\n")
        git(other, "add", "-A")
        git(other, "commit", "-q", "-m", "from elsewhere")
        git(other, "push", "-q", "origin", "main")
        write(os.path.join(self.repo, "README.md"), "edited, not staged\n")
        self.new_snapshot()
        proc = self.publish()
        self.assertEqual(proc.returncode, 2)
        self.assertIn("postponed", proc.stdout)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "M README.md")

    def test_remote_ahead_with_clean_tree_rebases(self):
        other = os.path.join(os.path.dirname(self.repo), "other")
        subprocess.run(["git", "clone", "-q", self.remote, other], check=True)
        for key, value in (("user.name", "t"), ("user.email", "t@example.com")):
            git(other, "config", key, value)
        write(os.path.join(other, "registry/x.yaml"), "name: x\n")
        git(other, "add", "-A")
        git(other, "commit", "-q", "-m", "from elsewhere")
        git(other, "push", "-q", "origin", "main")
        self.new_snapshot()
        proc = self.publish()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        files = self.remote_files()
        self.assertIn("registry/x.yaml", files)
        self.assertIn("data/snapshots/2026-12-14.json", files)


if __name__ == "__main__":
    unittest.main()
