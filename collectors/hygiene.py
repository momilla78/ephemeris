"""Repository hygiene across the local checkouts.

Three things that go wrong quietly and are caught by hand, if at all:

  remote_credential       a remote URL carrying a password or token, sitting in
                          plain text in .git/config.
  tracked_sensitive_file  a file git tracks whose name is reserved for secrets
                          (.env, *.pem, *.key, *secret*, *password*).
  gitignore_collision     a source file excluded by a pattern meant for secrets,
                          so it silently never reaches the repository. The
                          commit succeeds and CI passes; the code is just absent.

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
                   "*secret*", "*password*")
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

        for root in (os.path.expanduser(r) for r in roots):
            if not os.path.isdir(root):
                continue  # discovery already reports a missing root
            for entry in sorted(os.listdir(root)):
                path = os.path.join(root, entry)
                if entry.startswith(".") or not os.path.isdir(os.path.join(path, ".git")):
                    continue
                origin = repo_from_remote(_git(path, "remote", "get-url", "origin") or "")
                project = by_repo.get(normalize_repo(origin)) if origin else None
                self._remotes(result, path, entry, project)
                self._tracked(result, path, entry, project)
                self._collisions(result, path, entry, project)
        return result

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

    @staticmethod
    def _source_files(full: str, entry: str) -> List[str]:
        if not os.path.isdir(full):
            return [entry] if is_source(entry) else []
        found = []
        for dirpath, _, names in os.walk(full):
            found += [os.path.relpath(os.path.join(dirpath, n), full)
                      for n in names if is_source(n)]
        return sorted(found)
