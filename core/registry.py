"""Loads the hand-written project registry.

This is the one thing no tool can infer for you: which projects exist,
what state they are in, and which cloud accounts belong to them. Once it
exists, everything else is a join.
"""

import os
from typing import Any, Dict, List, Optional

import yaml

REGISTRY_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "registry")

REQUIRED_FIELDS = ["name", "status"]


class Project(dict):
    """A registry entry. dict subclass so it serialises straight to JSON."""

    @property
    def name(self) -> str:
        return self["name"]

    @property
    def status(self) -> str:
        return self["status"]

    @property
    def repo(self) -> Optional[str]:
        return self.get("repo")

    @property
    def _raw_aws(self) -> List[Any]:
        return (self.get("cloud", {}) or {}).get("aws_accounts", []) or []

    @property
    def aws_accounts(self) -> List[str]:
        """Account ids. Entries may be a bare id or {id, region}."""
        out = []
        for entry in self._raw_aws:
            out.append(str(entry["id"] if isinstance(entry, dict) else entry))
        return out

    @property
    def aws_regions(self) -> Dict[str, str]:
        """account id -> region. Scanning the wrong region finds nothing and
        says nothing, so the region belongs next to the account, not in a
        global default list."""
        out = {}
        for entry in self._raw_aws:
            if isinstance(entry, dict) and entry.get("region"):
                out[str(entry["id"])] = entry["region"]
        return out

    @property
    def gcp_projects(self) -> List[str]:
        return list((self.get("cloud", {}) or {}).get("gcp_projects", []))

    @property
    def cost_explanation(self) -> str:
        """Why this project's bill looks the way it does.

        A stopped project that still bills is not automatically waste, and
        no collector can tell the two apart: the difference lives in a
        decision someone made. Written here, it travels with the number.
        """
        return ((self.get("cost", {}) or {}).get("explanation") or "").strip()

    @property
    def expected_floor_monthly(self) -> Optional[float]:
        """What it costs while doing nothing, or None if there is no floor."""
        raw = (self.get("cost", {}) or {}).get("expected_floor_monthly")
        return None if raw is None else float(raw)


def load_registry(directory: str = REGISTRY_DIR) -> List[Project]:
    """Read every *.yaml in the registry folder, skipping files that start with
    an underscore. The demo passes examples/registry instead."""
    projects = []
    if not os.path.isdir(directory):
        return projects

    for fname in sorted(os.listdir(directory)):
        if fname.startswith("_") or not fname.endswith((".yaml", ".yml")):
            continue
        path = os.path.join(directory, fname)
        with open(path) as fh:
            data = yaml.safe_load(fh) or {}

        missing = [f for f in REQUIRED_FIELDS if f not in data]
        if missing:
            raise ValueError(
                "registry/{}: missing required field(s): {}".format(
                    fname, ", ".join(missing)
                )
            )
        projects.append(Project(data))

    check_uses(projects)
    return projects


def check_uses(projects: List[Project]) -> None:
    """Every `uses` entry names a registered project and says what for. A link to a
    renamed project would otherwise vanish from the map without a word."""
    names = {p.name for p in projects}
    for p in projects:
        for link in p.get("uses") or []:
            if (not isinstance(link, dict) or link.get("project") not in names - {p.name}
                    or not link.get("what")):
                raise ValueError(
                    "registry, {}: each `uses` needs `project`, the name of another "
                    "registered project, and `what`".format(p.name))


def build_attribution_index(projects: List[Project]) -> Dict[str, Any]:
    """Maps cloud identifiers back to project names.

    With one AWS account per project (an AWS Organizations layout),
    account id alone attributes cost and resources with no tagging needed -
    tags are the fallback, not the primary key.
    """
    by_aws_account = {}
    by_gcp_project = {}
    for p in projects:
        for acct in p.aws_accounts:
            by_aws_account[acct] = p.name
        for gcp in p.gcp_projects:
            by_gcp_project[gcp] = p.name
    return {"aws_account": by_aws_account, "gcp_project": by_gcp_project}


def attribute(index: Dict[str, Any], provider: str, account: str,
              tags: Optional[Dict[str, str]] = None) -> Optional[str]:
    """Best-effort attribution of a resource to a project.

    Account id first, then the Project tag. Returns None for orphans -
    which is itself the finding, since an unattributable resource is by
    definition also an untagged one.
    """
    key = "aws_account" if provider == "aws" else "gcp_project"
    hit = index.get(key, {}).get(account)
    if hit:
        return hit
    if tags:
        tagged = tags.get("Project") or tags.get("project")
        if tagged:
            return tagged
    return None
