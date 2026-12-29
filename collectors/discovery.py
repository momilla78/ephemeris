"""Discovery: what exists that the registry does not know about.

Every other collector starts from registry/*.yaml and asks about what is
listed there, so a project nobody registered is invisible by construction -
no error, no signal, just absence. GCP projects created on the fly (an API key
from a console wizard, for instance) are the classic case: they can go unnoticed
for months until someone lists them by hand.

This one runs the other way round: it lists what actually exists and reports
whatever the registry has no entry for.

  github   your non-archived repos
  local    git checkouts under the folders in rules.yaml (matched on origin,
           never on folder name: the two often differ)
  gcp      ACTIVE projects visible to Application Default Credentials

Read-only, and no new credentials: the `gh` session and ADC already in use.
When a source cannot be read it says so, instead of reporting nothing found.
"""

import json
import os
import re
import subprocess
from typing import Iterable, List, Optional, Set

from collectors.base import Collector, CollectorResult
from core.models import Signal

REGISTER_ACTION = ("cp registry/_template.yaml registry/{slug}.yaml  "
                   "# then fill in status, repo, cloud and kill_switch")

# https://github.com/owner/name(.git), with or without credentials embedded,
# and git@github.com:owner/name(.git).
_REMOTE = re.compile(r"github\.com[:/]([^/\s]+)/([^/\s]+?)(?:\.git)?/?$")


def normalize_repo(repo: str) -> str:
    return repo.strip().lower()


def repo_from_remote(url: str) -> Optional[str]:
    """owner/name from a GitHub remote URL, or None if it is not one."""
    match = _REMOTE.search((url or "").strip())
    if not match:
        return None
    return "{}/{}".format(match.group(1), match.group(2))


def unregistered(found: Iterable[str], known: Set[str]) -> List[str]:
    """Items in `found` with no counterpart in `known`, compared case-blind."""
    return sorted({f for f in found if normalize_repo(f) not in known})


def _slug(name: str) -> str:
    return name.rsplit("/", 1)[-1].lower()


class DiscoveryCollector(Collector):
    name = "discovery"

    def collect(self) -> CollectorResult:
        result = CollectorResult()
        cfg = self.ctx.get("rules", {}).get("discovery", {})
        projects = self.ctx["projects"]

        # Archived entries count as known: their repos and GCP projects are
        # supposed to exist and be dead, and that is already written down.
        known_repos = {normalize_repo(p.repo) for p in projects if p.repo}
        known_gcp = {normalize_repo(g) for p in projects for g in p.gcp_projects}
        known_gcp |= {normalize_repo(g) for g in cfg.get("gcp_ignore", [])}

        self._github(result, known_repos)
        self._local(result, known_repos, cfg.get("local_roots", []))
        self._gcp(result, known_gcp)
        return result

    def _blind(self, result: CollectorResult, where: str, why: str, action: str):
        result.signals.append(Signal(
            kind="discovery_blind", severity="medium", source=self.name,
            title="Discovery {} unreadable".format(where),
            detail="{} A new project on that side would not be reported: this "
                   "is blindness, not 'nothing new'.".format(why),
            action=action,
        ))

    def _github(self, result: CollectorResult, known: Set[str]):
        proc = subprocess.run(
            ["gh", "repo", "list", "--limit", "500", "--no-archived",
             "--json", "nameWithOwner,url"],
            capture_output=True, text=True, timeout=60,
        )
        if proc.returncode != 0:
            self._blind(result, "GitHub", "`gh repo list` failed: {}".format(
                (proc.stderr or "").strip()[:200]), "gh auth status")
            return
        repos = {r["nameWithOwner"]: r["url"] for r in json.loads(proc.stdout)}
        for repo in unregistered(repos, known):
            result.signals.append(Signal(
                kind="unregistered_repo", severity="medium", source=self.name,
                title="Unregistered repo: {}".format(repo),
                detail="It exists on GitHub and is not archived, but no file in "
                       "registry/ names it: no collector is watching it.",
                action=REGISTER_ACTION.format(slug=_slug(repo)),
                url=repos[repo],
            ))

    def _local(self, result: CollectorResult, known: Set[str], roots: List[str]):
        for root in (os.path.expanduser(r) for r in roots):
            if not os.path.isdir(root):
                self._blind(result, "local", "Folder {} does not exist.".format(root),
                            "Fix discovery.local_roots in rules/rules.yaml")
                continue
            for entry in sorted(os.listdir(root)):
                path = os.path.join(root, entry)
                if entry.startswith(".") or not os.path.isdir(path):
                    continue
                self._checkout(result, known, path)

    def _checkout(self, result: CollectorResult, known: Set[str], path: str):
        if not os.path.isdir(os.path.join(path, ".git")):
            result.signals.append(Signal(
                kind="checkout_without_git", severity="low", source=self.name,
                title="Folder without a git repository: {}".format(os.path.basename(path)),
                detail="{} is not a git repository. Every project should have "
                       "one before substantial work starts.".format(path),
                action="Create the repo on GitHub, then git clone into this folder",
            ))
            return
        proc = subprocess.run(["git", "-C", path, "remote", "get-url", "origin"],
                              capture_output=True, text=True)
        repo = repo_from_remote(proc.stdout) if proc.returncode == 0 else None
        if repo is None:
            result.signals.append(Signal(
                kind="unregistered_checkout", severity="low", source=self.name,
                title="Checkout without a GitHub origin: {}".format(os.path.basename(path)),
                detail="{} is a git repository but has no `origin` remote on "
                       "GitHub, so it cannot be matched against the "
                       "registry.".format(path),
                action="git -C {} remote add origin https://github.com/<owner>/<repo>".format(path),
            ))
            return
        if unregistered([repo], known):
            result.signals.append(Signal(
                kind="unregistered_checkout", severity="medium", source=self.name,
                title="Unregistered checkout: {}".format(os.path.basename(path)),
                detail="{} points to {}, which no file in registry/ "
                       "names.".format(path, repo),
                action=REGISTER_ACTION.format(slug=_slug(repo)),
            ))

    def _gcp(self, result: CollectorResult, known: Set[str]):
        try:
            import google.auth
            from google.auth.transport.requests import AuthorizedSession
            creds, _ = google.auth.default(
                scopes=["https://www.googleapis.com/auth/cloud-platform.read-only"])
            resp = AuthorizedSession(creds).get(
                "https://cloudresourcemanager.googleapis.com/v1/projects",
                params={"filter": "lifecycleState:ACTIVE"}, timeout=30)
            resp.raise_for_status()
            # One page holds 500 projects; this portfolio has a handful.
            found = [p["projectId"] for p in resp.json().get("projects", [])]
        except Exception as exc:  # noqa: BLE001
            first = (str(exc).strip().splitlines() or [repr(exc)])[0][:200]
            self._blind(result, "GCP", "Project list unreadable: {}".format(first),
                        "gcloud auth application-default login")
            return
        for gcp_project in unregistered(found, known):
            result.signals.append(Signal(
                kind="unregistered_gcp_project", severity="medium", source=self.name,
                title="Unregistered GCP project: {}".format(gcp_project),
                detail="It is ACTIVE but no file in registry/ lists it under "
                       "cloud.gcp_projects: its resources and costs stay invisible.",
                action="Add it to cloud.gcp_projects of the right project, "
                       "or to discovery.gcp_ignore in rules/rules.yaml",
                url="https://console.cloud.google.com/home/dashboard?project={}".format(
                    gcp_project),
            ))
