"""GitHub collector.

Shells out to the `gh` CLI so it reuses the login you already have -
no personal access token to store, rotate or leak into a .env.

Emits: repo hygiene signals, critical CVEs, high CVEs that reach runtime, README
score. Deliberately does NOT emit the rest: development-only and lower-severity
updates on dormant projects are noise, and that debt is paid when they reopen.
"""

import base64
import json
import subprocess
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from collectors.base import Collector, CollectorResult
from core.models import Signal
from core.readme_score import PASS_SCORE, score_readme


# How many critical CVEs get their own row before the list is summarised.
# Kept generous on purpose: a short cap can hide a critical advisory behind
# several lower-priority ones without saying so.
CVE_LIST_CAP = 12


GH_TIMEOUT = 60
# What GitHub answers for a repo without that thing: a missing README, Dependabot off.
_ABSENT = ("HTTP 403", "HTTP 404", "HTTP 410")


class GhError(OSError):
    """GitHub did not answer: not the same as "there is nothing there"."""


def _gh(path: str) -> Optional[Any]:
    """One `gh api` call. None means GitHub answered 403, 404 or 410, which is a normal
    state. Anything else (network, 5xx, timeout, expired session) raises GhError: a day
    without an answer must not look like a repository without alerts."""
    where = path.split("?")[0]
    try:
        proc = subprocess.run(
            ["gh", "api", "-H", "Accept: application/vnd.github+json", path],
            capture_output=True, text=True, timeout=GH_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        raise GhError("gh api {}: no answer in {}s".format(where, GH_TIMEOUT)) from None
    if proc.returncode != 0:
        if "rate limit" not in proc.stderr and any(code in proc.stderr for code in _ABSENT):
            return None
        raise GhError("gh api {}: exit {}".format(where, proc.returncode))
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise GhError("gh api {}: not JSON".format(where)) from None


def _days_since(iso: Optional[str]) -> Optional[int]:
    if not iso:
        return None
    dt = datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - dt).days


def _one_per_advisory(alerts: Any) -> List[Dict]:
    """The same advisory is one alert per manifest (package.json and the
    lockfile, say). It is one problem, and the signal id must not depend on how
    many files mention it.

    The `state=open` filter is not trusted on its own: GitHub has been seen
    returning an alert under it whose own state had said `fixed` for two weeks,
    and it was reported every day."""
    if not isinstance(alerts, list):
        return []
    seen, unique = set(), []
    for alert in alerts:
        if alert.get("state", "open") != "open":
            continue
        ghsa = alert.get("security_advisory", {}).get("ghsa_id")
        if ghsa and ghsa in seen:
            continue
        seen.add(ghsa)
        unique.append(alert)
    return unique


def _cve_title(prefix: str, pkg: str, advisory: Dict) -> str:
    """Names the advisory because the title makes the signal id: with the package
    alone, a second critical on `next` would look like the one already known."""
    ghsa = advisory.get("ghsa_id")
    return "{} in {} ({})".format(prefix, pkg, ghsa) if ghsa else "{} in {}".format(prefix, pkg)


class GitHubCollector(Collector):
    name = "github"

    def collect(self) -> CollectorResult:
        result = CollectorResult()
        rules = self.ctx.get("rules", {}).get("github", {})
        stale_days = rules.get("stale_after_days", 90)

        for project in self.ctx["projects"]:
            repo = project.get("repo")
            if not repo:
                continue
            if project.get("status") == "archived":
                continue

            try:
                meta = _gh("repos/{}".format(repo))
            except GhError as exc:
                result.errors.append("github: {}".format(exc))
                continue
            if meta is None:
                result.errors.append(
                    "github: cannot read repo {} (missing or no access)".format(repo)
                )
                continue

            if meta.get("archived"):
                # GitHub turns Dependabot off on archive, and staleness is the
                # point of an archive rather than a finding. Report only the
                # disagreement, if there is one.
                if project.get("status") != "archived":
                    result.signals.append(Signal(
                        kind="status_mismatch", severity="info", source=self.name,
                        project=project["name"],
                        title="Repo archived but project declared {}".format(
                            project.get("status")),
                        detail="{} is archived on GitHub. If the project is really "
                               "over, align its status; if the code moved, remove "
                               "the repo field.".format(repo),
                        action="Update registry/{}.yaml".format(project["name"]),
                        url=meta.get("html_url", ""),
                    ))
                continue

            self._repo_signals(project, repo, meta, stale_days, result)
            for check in (self._cve_signals, self._ci_signals, self._readme_signals):
                try:
                    check(project, repo, result)
                except GhError as exc:
                    result.errors.append("github: {}".format(exc))

        return result

    # --- individual checks -------------------------------------------------

    def _repo_signals(self, project, repo, meta, stale_days, result):
        idle = _days_since(meta.get("pushed_at"))
        project["last_push_days"] = idle
        project["repo_url"] = meta.get("html_url", "")
        project["default_branch"] = meta.get("default_branch")

        # Dormant is a legitimate state - we report the fact, we don't nag.
        # The severity is what changes: a stale PRODUCTION repo is a problem.
        if idle is not None and idle > stale_days:
            sev = "medium" if project.get("status") == "production" else "info"
            result.signals.append(Signal(
                kind="stale_repo", severity=sev, source=self.name,
                project=project["name"],
                title="No push for {} days".format(idle),
                detail="Last push on {}. Declared status: {}.".format(
                    repo, project.get("status")),
                value=float(idle),
                action="Review whether the project is still relevant, then update "
                       "`status` in registry/{}.yaml".format(project["name"]),
                url=meta.get("html_url", ""),
            ))

    def _cve_signals(self, project, repo, result):
        alerts = _gh("repos/{}/dependabot/alerts?state=open&severity=critical"
                     "&per_page=100".format(repo))
        if alerts is None:
            # Dependabot off, or no access. Worth knowing, not worth alarming.
            result.signals.append(Signal(
                kind="cve_scanning_off", severity="low", source=self.name,
                project=project["name"],
                title="Dependabot alerts unreadable",
                detail="Repo {} exposes no Dependabot alerts: scanning is off "
                       "or permissions are insufficient.".format(repo),
                action="Enable Dependabot alerts in Settings > Code security",
                url="https://github.com/{}/settings/security_analysis".format(repo),
            ))
            return

        self._dismissed_signals(project, repo, result)
        self._high_runtime_signals(project, repo, result)

        alerts = _one_per_advisory(alerts)
        if not alerts:
            return

        project["critical_cves"] = len(alerts)

        # Listing is capped so one bad repo cannot flood the page, but the cap
        # must announce itself: a silent cap can drop the most severe alert of
        # the set. A truncated list that looks complete is the same failure
        # this tool exists to catch, committed by the tool itself.
        for alert in alerts[:CVE_LIST_CAP]:
            adv = alert.get("security_advisory", {})
            pkg = alert.get("dependency", {}).get("package", {}).get("name", "?")
            result.signals.append(Signal(
                kind="critical_cve", severity="critical", source=self.name,
                project=project["name"],
                title=_cve_title("Critical CVE", pkg, adv),
                detail=adv.get("summary", "")[:300],
                value=float(len(alerts)),
                action="Update {} - the one kind of dependency worth touching "
                       "on a dormant project".format(pkg),
                url=alert.get("html_url", ""),
            ))

        hidden = len(alerts) - CVE_LIST_CAP
        if hidden > 0:
            result.signals.append(Signal(
                kind="critical_cve_truncated", severity="critical",
                source=self.name, project=project["name"],
                title="{} more critical CVEs not listed".format(hidden),
                detail="The repo has {} open critical CVEs; {} appear here. "
                       "The rest exist and must be looked at on "
                       "GitHub.".format(len(alerts), CVE_LIST_CAP),
                value=float(hidden),
                action="gh api repos/{}/dependabot/alerts"
                       "?state=open\\&severity=critical".format(repo),
                url="https://github.com/{}/security/dependabot".format(repo),
            ))

    def _high_runtime_signals(self, project, repo, result):
        """High severity, runtime scope: the middle the critical filter hid.

        A high on `next` stayed invisible for three weeks behind that filter.
        Development scope stays out: it never reaches what gets served.
        """
        alerts = _gh("repos/{}/dependabot/alerts?state=open&severity=high"
                     "&scope=runtime&per_page=100".format(repo))
        if alerts is None:
            result.errors.append("github: cannot read high alerts on {}".format(repo))
            return
        alerts = _one_per_advisory(alerts)
        if not alerts:
            return

        project["high_runtime_cves"] = len(alerts)
        for alert in alerts[:CVE_LIST_CAP]:
            adv = alert.get("security_advisory", {})
            pkg = alert.get("dependency", {}).get("package", {}).get("name", "?")
            result.signals.append(Signal(
                kind="high_runtime_cve", severity="high", source=self.name,
                project=project["name"],
                title=_cve_title("High runtime CVE", pkg, adv),
                detail=adv.get("summary", "")[:300],
                value=float(len(alerts)),
                action="Update {}".format(pkg),
                url=alert.get("html_url", ""),
            ))

        hidden = len(alerts) - CVE_LIST_CAP
        if hidden > 0:
            result.signals.append(Signal(
                kind="high_runtime_cve_truncated", severity="high",
                source=self.name, project=project["name"],
                title="{} more high runtime CVEs not listed".format(hidden),
                detail="The repo has {}; {} appear here.".format(
                    len(alerts), CVE_LIST_CAP),
                value=float(hidden),
                url="https://github.com/{}/security/dependabot".format(repo),
            ))

    def _dismissed_signals(self, project, repo, result):
        """Risks someone accepted on purpose, kept visible.

        Dismissing a Dependabot alert removes it from `state=open`, so a
        repo that has consciously accepted three advisories looks exactly
        like a repo that has none. That is the same failure as a silent
        zero on a cost line: the number is right and the meaning is lost.

        Reported as info, never as a problem - the point is that the
        decision stays readable, and that it can be revisited when the
        reason behind it stops holding.
        """
        dismissed = _gh("repos/{}/dependabot/alerts?state=dismissed".format(repo))
        if not isinstance(dismissed, list) or not dismissed:
            return

        project["dismissed_cves"] = len(dismissed)
        for alert in dismissed[:5]:
            pkg = alert.get("dependency", {}).get("package", {}).get("name", "?")
            reason = alert.get("dismissed_reason") or "no reason recorded"
            comment = (alert.get("dismissed_comment") or "").strip()
            result.signals.append(Signal(
                kind="cve_accepted", severity="info", source=self.name,
                project=project["name"],
                title="CVE accepted in {} ({})".format(pkg, reason),
                detail=comment or "No reason written when it was dismissed: "
                                  "without one, in six months it will look "
                                  "like an oversight instead of a choice.",
                value=float(len(dismissed)),
                action="Review whether the reason still holds",
                url=alert.get("html_url", ""),
            ))

    def _ci_signals(self, project, repo, result):
        """The last finished run of each workflow on the default branch."""
        branch = quote(project.get("default_branch") or "main", safe="")
        answer = _gh("repos/{}/actions/runs?branch={}&status=completed"
                     "&exclude_pull_requests=true&per_page=100".format(repo, branch))
        if answer is None:
            return  # Actions off
        latest = {}
        for run in answer.get("workflow_runs", []):  # newest first
            # Dependabot and CodeQL default setup run as "dynamic": not this repo's CI.
            if (run.get("event") in ("dynamic", "pull_request", "pull_request_target")
                    or run.get("conclusion") in ("skipped", "cancelled", "neutral")):
                continue
            latest.setdefault(run.get("workflow_id"), run)
        dormant = project.get("status") == "dormant"
        for run in latest.values():
            if run.get("conclusion") not in ("failure", "timed_out", "startup_failure"):
                continue
            result.signals.append(Signal(
                kind="ci_dormant_failing" if dormant else "ci_failing",
                severity="low" if dormant else "medium", source=self.name,
                project=project["name"],
                title="CI failing: {}".format(run.get("name") or "workflow"),
                detail="Last finished run on {}: {} ({}).".format(
                    run.get("head_branch"), run.get("conclusion"),
                    str(run.get("created_at", ""))[:10]),
                action="Open the run and fix it, or disable the workflow if nobody needs it",
                url=run.get("html_url", ""),
            ))

    def _readme_signals(self, project, repo, result):
        readme = _gh("repos/{}/readme".format(repo))
        body = ""
        if readme and readme.get("content"):
            try:
                body = base64.b64decode(readme["content"]).decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                body = ""

        has_env = _gh("repos/{}/contents/.env.example".format(repo)) is not None
        scored = score_readme(body, has_env_example=has_env)
        project["readme"] = scored

        if not scored["passing"]:
            result.signals.append(Signal(
                kind="readme_below_threshold", severity="low", source=self.name,
                project=project["name"],
                title="README {}/{} (threshold {})".format(
                    scored["score"], scored["max"], PASS_SCORE),
                detail="Missing: {}".format(", ".join(scored["missing"][:6])),
                value=float(PASS_SCORE - scored["score"]),
                action="Complete the missing sections in the README of {}".format(repo),
                url="https://github.com/{}".format(repo),
            ))
