"""Repository hygiene across the local checkouts.

Things that go wrong quietly and are caught by hand, if at all:

  remote_credential       a remote URL carrying a password or token, sitting in
                          plain text in .git/config.
  tracked_sensitive_file  a file git tracks whose name is reserved for secrets
                          (.env, *.pem, *.key, *secret*, *password*).
  gitignore_collision     a source file excluded by a pattern meant for secrets,
                          so it silently never reaches the repository. The
                          commit succeeds and CI passes; the code is just absent.
  public_copy_behind      the original of a public copy has commits, on the paths
                          the copy follows, after the one the copy was aligned to
                          (`synced_from` in the registry). A reminder, not a fault:
                          what to port is a decision, so it stays on the dashboard.
  pre_commit_missing      a checkout with scripts/check-not-ignored.sh but no pre-commit
                          hook that runs it. Hooks are not cloned.

Reads each checkout with plain git commands and never writes. A remote URL
is never copied into a signal: the signal says which checkout and which remote.
"""

import fnmatch
import os
import re
import shlex
import subprocess
from typing import List, Optional

from collectors.base import Collector, CollectorResult
from collectors.discovery import normalize_repo, repo_from_remote
from core.models import Signal

# https://user:password@host, or a bare token used as the user name.
_USERINFO = re.compile(r"^[a-z][a-z0-9+.-]*://([^/@\s]+)@", re.IGNORECASE)
_TOKEN_USER = re.compile(r"^(gh[pousr]_|github_pat_)")

# Names reserved for secrets (the sensitive-file patterns of a .gitignore).
# .env.example is not one of them: it documents variables, it holds no values.
SENSITIVE_NAMES = (".env", ".env.local", ".env.*.local", "*.pem", "*.key",
                   "*secret*", "*password*", ".env.production", ".env.development",
                   "credentials.json", "service-account*.json", "*.tfstate", "*.tfstate.*",
                   "id_rsa", "id_ed25519", "*.p12")
# Words that, inside an ignore pattern, mean "this is meant to hide a secret".
RESERVED_WORDS = ("secret", "password", "key", ".env", "pem")
# What counts as source when an ignore pattern swallows it. Config formats
# (json, yaml) are left out: they are as likely to be a secret as not.
SOURCE_EXTENSIONS = {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".tf",
                     ".sql", ".sh", ".go", ".rs", ".java", ".rb", ".php",
                     ".swift", ".kt", ".c", ".cpp", ".h"}


def credential_in_url(url: str) -> bool:
    match = _USERINFO.match((url or "").strip())
    if not match:
        return False  # ssh://git@host and git@host:path carry no secret
    userinfo = match.group(1)
    return ":" in userinfo or bool(_TOKEN_USER.match(userinfo))


def is_sensitive_name(path: str) -> bool:
    """Any path component, because a folder named password-reset counts."""
    return any(fnmatch.fnmatch(part.lower(), pattern)
               for part in path.split("/") for pattern in SENSITIVE_NAMES)


def is_source(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in SOURCE_EXTENSIONS


def _git(path: str, *args: str) -> Optional[str]:
    proc = subprocess.run(["git", "-C", path, *args], capture_output=True, text=True)
    return proc.stdout if proc.returncode == 0 else None


class HygieneCollector(Collector):
    name = "hygiene"

    def collect(self) -> CollectorResult:
        result = CollectorResult()
        roots = self.ctx.get("rules", {}).get("discovery", {}).get("local_roots", [])
        by_repo = {normalize_repo(p.repo): p.name
                   for p in self.ctx["projects"] if p.repo}
        checkouts = {}  # project name -> local path

        for root in (os.path.expanduser(r) for r in roots):
            if not os.path.isdir(root):
                continue  # discovery already reports a missing root
            for entry in sorted(os.listdir(root)):
                path = os.path.join(root, entry)
                if entry.startswith(".") or not os.path.isdir(os.path.join(path, ".git")):
                    continue
                origin = repo_from_remote(_git(path, "remote", "get-url", "origin") or "")
                project = by_repo.get(normalize_repo(origin)) if origin else None
                if project:
                    checkouts.setdefault(project, path)
                self._remotes(result, path, entry, project)
                self._tracked(result, path, entry, project)
                self._collisions(result, path, entry, project)
                self._pre_commit(result, path, entry, project)
        self._public_copies(result, checkouts)
        return result

    def _public_copies(self, result: CollectorResult, checkouts):
        """Is each public copy aligned with its original?

        `synced_from` is the commit of the original the copy was last aligned
        to, or judged against. Only commits touching `sync_paths` count: the
        original also changes for reasons that never reach the copy (daily
        snapshots, registry edits, private notes). Without them, the paths both
        repositories share at the top level.
        """
        for copy in (p for p in self.ctx["projects"] if p.get("public_copy_of")):
            original = copy["public_copy_of"]
            fix = "registry/: synced_from: <commit of {}> in the entry of {}".format(
                original, copy.name)
            if not copy.get("synced_from"):
                self._copy_signal(result, copy.name, original,
                                  "Unknown which commit of the original it is aligned to.",
                                  "Add to " + fix)
                continue
            path = checkouts.get(original)
            if not path:
                self._copy_signal(result, copy.name, original,
                                  "No local checkout of {} under discovery.local_roots: "
                                  "the alignment cannot be checked.".format(original),
                                  "Clone {} under one of discovery.local_roots".format(original))
                continue
            since = str(copy["synced_from"])
            if _git(path, "cat-file", "-e", since + "^{commit}") is None:
                self._copy_signal(result, copy.name, original,
                                  "Commit {} does not exist in {}.".format(since, original),
                                  "Fix " + fix)
                continue
            paths = copy.get("sync_paths") or self._shared_paths(path, checkouts.get(copy.name))
            if not paths:
                continue  # nothing in common: an empty path list would count every commit
            log = _git(path, "log", "--format=%h", since + "..HEAD", "--", *paths) or ""
            behind = len(log.split())
            if behind:
                self._copy_signal(result, copy.name, original,
                                  "{} commit(s) in {} after {} touch {}.".format(
                                      behind, original, since[:7], ", ".join(paths)),
                                  "In a session of {}: port what is needed (read-only on "
                                  "the original), then update ".format(copy.name) + fix)

    @staticmethod
    def _shared_paths(original: str, copy: Optional[str]) -> List[str]:
        if not copy:
            return ["."]

        def top(repo: str) -> set:
            return set((_git(repo, "ls-tree", "--name-only", "HEAD") or "").split())

        return sorted(top(original) & top(copy))

    def _copy_signal(self, result: CollectorResult, copy: str, original: str,
                     detail: str, action: str):
        # No count in the title: it is part of the signal id, and would make a
        # new signal at every commit.
        result.signals.append(Signal(
            kind="public_copy_behind", severity="low", source=self.name,
            project=copy,
            title="Public copy {} to align with {}".format(copy, original),
            detail=detail, action=action,
        ))

    def _remotes(self, result: CollectorResult, path: str, name: str, project):
        for line in (_git(path, "config", "--get-regexp", r"^remote\..*\.url$") or "").splitlines():
            key, _, url = line.partition(" ")
            if not credential_in_url(url):
                continue
            remote = key[len("remote."):-len(".url")]
            result.signals.append(Signal(
                kind="remote_credential", severity="high", source=self.name,
                project=project,
                title="Credential in the git remote of {}".format(name),
                detail="Remote '{}' carries a user and password or a token in "
                       "its address. It sits in plain text in .git/config and in "
                       "every log that prints the URL.".format(remote),
                # Names come from the repo: quoted, so a pasted command stays one.
                action="Revoke the token, then: git -C {} remote set-url {} "
                       "https://github.com/<owner>/<repo>.git "
                       "&& gh auth setup-git".format(shlex.quote(path), shlex.quote(remote)),
            ))

    def _tracked(self, result: CollectorResult, path: str, name: str, project):
        files = (_git(path, "ls-files", "-z") or "").split("\0")
        for file in sorted(f for f in files if f and is_sensitive_name(f)):
            result.signals.append(Signal(
                kind="tracked_sensitive_file", severity="high", source=self.name,
                project=project,
                title="File with a reserved name in repo {}: {}".format(name, file),
                detail="git tracks it, but its name is reserved for secrets in "
                       ".gitignore. Either it holds a secret, and must leave the "
                       "history, or it must be renamed.",
                action="git -C {} rm --cached -- {}  # then rotate the secret "
                       "if it held one".format(shlex.quote(path), shlex.quote(file)),
            ))

    def _collisions(self, result: CollectorResult, path: str, name: str, project):
        out = _git(path, "ls-files", "--others", "--ignored",
                   "--exclude-standard", "--directory", "-z") or ""
        for entry in (e for e in out.split("\0") if e):
            check = _git(path, "check-ignore", "-v", "--", entry.rstrip("/"))
            pattern = check.split("\t")[0].split(":", 2)[-1] if check else ""
            if not any(word in pattern.lower() for word in RESERVED_WORDS):
                continue  # node_modules, .venv, dist...: ignored on purpose
            source = self._source_files(os.path.join(path, entry), entry)
            if not source:
                continue  # a real .env or a .pem: ignored, as intended
            result.signals.append(Signal(
                kind="gitignore_collision", severity="high", source=self.name,
                project=project,
                title="Gitignore collision in {}: {}".format(name, entry),
                detail="{} is excluded by pattern '{}' and holds source code "
                       "({}): git add skips it silently, the code will never "
                       "reach the repository.".format(
                           entry, pattern, ", ".join(source[:3])),
                action="Rename the file or folder (e.g. credential-*): never "
                       "a !pattern exception in .gitignore",
            ))

    def _pre_commit(self, result: CollectorResult, path: str, name: str, project):
        if not os.path.isfile(os.path.join(path, "scripts", "check-not-ignored.sh")):
            return
        # --git-path follows core.hooksPath.
        hook = (_git(path, "rev-parse", "--git-path", "hooks/pre-commit") or "").strip()
        hook = os.path.join(path, hook)
        try:
            with open(hook, encoding="utf-8") as fh:
                runs = "check-not-ignored.sh" in fh.read() and os.access(hook, os.X_OK)
        except OSError:
            runs = False
        if not runs:
            result.signals.append(Signal(
                kind="pre_commit_missing", severity="low", source=self.name,
                project=project,
                title="No pre-commit hook in {}".format(name),
                detail="Nothing checks before a commit whether .gitignore hides a source "
                       "file. Hooks do not come with git clone.",
                action="scripts/install_pre_commit.sh {}".format(shlex.quote(path)),
            ))

    @staticmethod
    def _source_files(full: str, entry: str) -> List[str]:
        if not os.path.isdir(full):
            return [entry] if is_source(entry) else []
        found = []
        for dirpath, _, names in os.walk(full):
            found += [os.path.relpath(os.path.join(dirpath, n), full)
                      for n in names if is_source(n)]
        return sorted(found)
