"""Programs a project carries inside its own app, where a package manager never reaches.

Works from `bundled_programs:` in the registry: the path, in the project's repo, of a
lock file with one program per line (name, version, URL, SHA-256). Each version is
compared with the project's GitHub releases and with the osv.dev advisories.

osv.dev alone is not enough: some publishers patch vulnerabilities and say so only in
the release notes. So the notes of every release newer than
ours are read too, for the few phrases that announce a fix and not just the word
"security", which restic uses for Windows security descriptors.

The lock file is the one on the default branch: what the next build will carry, not a
proof of what is installed. What leaves the machine: public program names and versions.
Advisories are looked up in the Go ecosystem of osv.dev, where the programs this was
built for publish them.
"""

import base64
import json
import re
import urllib.request
from typing import Dict, List, Optional, Tuple

from collectors.base import Collector, CollectorResult
from collectors.github import _gh
from collectors.security import is_accepted, load_accepted
from core.models import Signal

TIMEOUT_SECONDS = 15
OSV_URL = "https://api.osv.dev/v1/query"
VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")
SECURITY_NOTE = re.compile(
    r"\bSecurity #\d+|\bvulnerabilit(?:y|ies)\b|\bCVE-\d{4}-\d+|\bGHSA-\w{4}-", re.I)
# GitHub's words for the severity of an advisory, worst last.
SEVERITY = {"LOW": "low", "MODERATE": "medium", "HIGH": "high", "CRITICAL": "critical"}
RANK = list(SEVERITY.values())


def _version(text: str) -> Optional[Tuple[int, ...]]:
    match = VERSION.fullmatch(text or "")
    return tuple(int(n) for n in match.groups()) if match else None


def _dotted(version: Tuple[int, ...]) -> str:
    return ".".join(str(n) for n in version)


def _read_lock(repo: str, path: str) -> Dict[str, Tuple[int, ...]]:
    """name -> version. Raises ValueError on anything it does not understand: a
    skipped line would be a program nobody watches."""
    answer = _gh("repos/{}/contents/{}".format(repo, path))
    if not isinstance(answer, dict) or not answer.get("content"):
        raise ValueError("file not readable on GitHub")
    programs = {}
    for line in base64.b64decode(answer["content"]).decode("utf-8").splitlines():
        fields = line.split()
        if not fields or fields[0].startswith("#"):
            continue
        version = _version(fields[1]) if len(fields) > 1 else None
        if version is None:
            raise ValueError("a line has no name and version")
        programs[fields[0]] = version
    if not programs:
        raise ValueError("no program listed")
    return programs


def _newer_releases(repo: str, current: Tuple[int, ...]) -> List[Tuple[Tuple[int, ...], str]]:
    """(version, notes) of the stable releases after ours, oldest first."""
    answer = _gh("repos/{}/releases?per_page=100".format(repo))
    stable = [(_version(r.get("tag_name")), r.get("body") or "")
              for r in (answer if isinstance(answer, list) else [])
              if not r.get("draft") and not r.get("prerelease")]
    stable = [r for r in stable if r[0]]
    if not stable:
        raise ValueError("list of releases not readable")
    return sorted(r for r in stable if r[0] > current)


def _advisories(package: str, version: Tuple[int, ...]) -> Dict[str, str]:
    """advisory id -> severity, one per problem: osv.dev lists the same one under
    its GitHub id and its Go id, and only the first has a severity."""
    query = {"package": {"name": package, "ecosystem": "Go"}, "version": _dotted(version)}
    request = urllib.request.Request(
        OSV_URL, data=json.dumps(query).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "Ephemeris-helpers"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        vulns = json.load(response).get("vulns", [])
    found, seen = {}, set()
    for vuln in sorted(vulns, key=lambda v: not v["id"].startswith("GHSA-")):
        names = {vuln["id"], *vuln.get("aliases", [])}
        if not names & seen:
            word = (vuln.get("database_specific") or {}).get("severity")
            found[vuln["id"]] = SEVERITY.get(word, "medium")
        seen |= names
    return found


class HelpersCollector(Collector):
    name = "helpers"

    def collect(self) -> CollectorResult:
        result = CollectorResult()
        tools = self.ctx.get("rules", {}).get("helpers", {}).get("tools", {})
        accepted = load_accepted()
        for project in self.ctx["projects"]:
            path = project.get("bundled_programs")
            if not path or project.get("status") == "archived":
                continue
            try:
                programs = _read_lock(project["repo"], path)
            except (OSError, ValueError) as exc:
                self._blind(result, project["name"], path, str(exc))
                continue
            for program, version in programs.items():
                if program not in tools:
                    self._blind(result, project["name"], program,
                                "missing from rules.yaml, helpers.tools")
                    continue
                self._program(result, project["name"], program, version,
                              tools[program], accepted)
        return result

    def _blind(self, result, project, what, why):
        result.signals.append(Signal(
            kind="helpers_blind", severity="medium", source=self.name, project=project,
            title="Version cannot be checked: {}".format(what),
            detail="The check of the programs bundled in the app could not "
                   "finish ({}): it does not mean they are up to date.".format(why),
            action="If it repeats, look at collectors/helpers.py and rules.yaml",
        ))

    def _program(self, result, project, program, version, tool, accepted):
        newer, advisories = [], {}
        try:
            newer = _newer_releases(tool["repo"], version)
        except (OSError, ValueError) as exc:
            self._blind(result, project, program, str(exc))
        try:
            advisories = {
                i: s for i, s in _advisories(tool["osv"], version).items()
                if not is_accepted(accepted, (project,), "osv", i, program)}
        except (OSError, ValueError, KeyError) as exc:
            self._blind(result, project, "security advisories of " + program,
                        type(exc).__name__)

        # One signal per program, the most serious thing known about it. The title
        # makes the signal id: it names what would make it a new problem.
        now = "{} {}".format(program, _dotted(version))
        latest = _dotted(newer[-1][0]) if newer else ""
        releases = "https://github.com/{}/releases".format(tool["repo"])
        if advisories:
            ids = ", ".join(sorted(advisories))
            kind, severity = "helper_vulnerable", max(advisories.values(), key=RANK.index)
            title = "Vulnerable program in the app: {} ({})".format(now, ids)
            detail = "Advisories published for this version: {}.".format(ids)
            url = "https://osv.dev/vulnerability/{}".format(sorted(advisories)[0])
        elif any(SECURITY_NOTE.search(notes) for _, notes in newer):
            kind, severity, url = "helper_security_update", "medium", releases
            title = "Security update for a program in the app: {} -> {}".format(
                now, latest)
            fixed = [_dotted(v) for v, notes in newer if SECURITY_NOTE.search(notes)]
            detail = ("The release notes announce security fixes in: "
                      "{}.".format(", ".join(fixed)))
        elif newer:
            kind, severity, url = "helper_outdated", "low", releases
            title = "Program in the app not up to date: {} -> {}".format(now, latest)
            detail = "{} newer release(s), none announces a security " \
                     "fix.".format(len(newer))
        else:
            return
        result.signals.append(Signal(
            kind=kind, severity=severity, source=self.name, project=project, title=title,
            detail=detail + " A package manager does not update it: it is inside the app.",
            url=url,
            action="In {}: update {} to {} in the lock file, then test, build and "
                   "install the app".format(project, program, latest)
                   if latest else "No fixed release yet: read the advisory",
        ))
