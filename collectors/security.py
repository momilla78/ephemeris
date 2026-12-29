"""Security scanning across the local checkouts (level 1), plus the reminders and
results of the two manual checks (level 2, review by Claude; level 3, passive scan
of the live sites).

Four open-source scanners, all run locally on every non-archived checkout:

  osv-scanner  vulnerable dependencies, from lockfiles and from the Python
               environments actually installed. Manifests are read with
               --no-resolve: guessing the indirect dependencies of a
               requirements.txt produced wrong versions and false alerts, while
               the packages of the real .venv are exact - and they are what
               Dependabot cannot see. They are read from the *.dist-info
               metadata, never by running the venv's python: a checkout cloned
               from a third party must not get to execute code in this job.
  gitleaks     secrets anywhere in the git history, always with --redact.
  semgrep      static analysis of the code, ERROR severity only.
  trivy        Terraform and Dockerfile misconfigurations, HIGH and CRITICAL only.

What is filtered, and why, lives in rules.yaml (`security:`) and in
security/accepted.yaml: a finding that is judged once does not come back every
morning. An advisory Dependabot already knows for that repo is left to the
github collector, which applies its own policy to it.

Nothing found is ever copied verbatim from a secret: gitleaks findings carry the
rule, the file and the commit, never the match.
"""

import glob
import json
import os
import shutil
import subprocess
import tempfile
from datetime import date
from fnmatch import fnmatch
from typing import Dict, Iterable, List, Optional, Set, Tuple

import yaml

from collectors.base import Collector, CollectorResult
from collectors.discovery import normalize_repo, repo_from_remote
from collectors.github import _gh
from core.models import Signal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ACCEPTED_PATH = os.path.join(ROOT, "security", "accepted.yaml")
REVIEWS_DIR = os.path.join(ROOT, "data", "security", "reviews")
SITE_SCANS_DIR = os.path.join(ROOT, "data", "security", "site-scans")

TOOLS = ("osv-scanner", "gitleaks", "semgrep", "trivy")
# launchd hands the job a minimal PATH; Homebrew is where these live.
EXTRA_PATH = "/opt/homebrew/bin:/usr/local/bin"
TIMEOUT = 300

# Trivy rates a misconfiguration, not an exploit: one notch below a vulnerable
# dependency, so only a CRITICAL one reaches Slack.
TRIVY_SEVERITY = {"CRITICAL": "high", "HIGH": "medium"}
# ZAP risk codes: 3 high, 2 medium. Low and informational stay out.
ZAP_SEVERITY = {"3": "high", "2": "medium"}


def which(tool: str) -> Optional[str]:
    path = os.environ.get("PATH", "") + ":" + EXTRA_PATH
    return shutil.which(tool, path=path)


def cvss_severity(score: Optional[str]) -> str:
    try:
        value = float(score)
    except (TypeError, ValueError):
        return "medium"  # unscored: worth a look, not an alarm
    if value >= 9.0:
        return "critical"
    if value >= 7.0:
        return "high"
    if value >= 4.0:
        return "medium"
    return "low"


def load_accepted(path: str = ACCEPTED_PATH) -> List[Dict]:
    if not os.path.exists(path):
        return []
    with open(path) as fh:
        return yaml.safe_load(fh) or []


def is_accepted(accepted: List[Dict], names: Iterable[str], tool: str,
                rule: str, path: str) -> bool:
    """An entry names the project (registry name or checkout folder), the tool,
    the rule, and optionally a path glob. Every accepted entry carries a reason."""
    names = set(n for n in names if n)
    for entry in accepted:
        if entry.get("project") not in names or entry.get("tool") != tool:
            continue
        if entry.get("rule") != rule:
            continue
        if fnmatch(path or "", entry.get("path") or "*"):
            return True
    return False


def latest_dated(directory: str, pattern: str = "*") -> Optional[Tuple[date, str]]:
    """The newest YYYY-MM-DD* file or folder in a directory."""
    best = None
    for path in glob.glob(os.path.join(directory, pattern)):
        stem = os.path.basename(path)[:10]
        try:
            day = date.fromisoformat(stem)
        except ValueError:
            continue
        if best is None or day > best[0]:
            best = (day, path)
    return best


def venv_packages(venv: str) -> List[str]:
    """name==version for every package installed in a venv, read from the
    *.dist-info/METADATA files (the same data `pip freeze` prints) without
    running anything from the venv. Symlinked metadata is skipped: it could point
    outside the checkout."""
    pins = set()
    pattern = os.path.join(venv, "lib", "python*", "site-packages", "*.dist-info", "METADATA")
    for meta in glob.glob(pattern):
        if os.path.islink(meta) or os.path.islink(os.path.dirname(meta)):
            continue
        name = version = None
        try:
            with open(meta, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if not line.strip():
                        break  # end of the headers
                    key, _, value = line.partition(":")
                    if key == "Name":
                        name = value.strip()
                    elif key == "Version":
                        version = value.strip()
        except OSError:
            continue
        if name and version:
            pins.add("{}=={}".format(name, version))
    return sorted(pins)


def _run(cmd: List[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT)


class SecurityCollector(Collector):
    name = "security"

    def collect(self) -> CollectorResult:
        result = CollectorResult()
        rules = self.ctx.get("rules", {})
        cfg = rules.get("security", {})
        self.ignore = set(cfg.get("ignore_rules", []))
        self.accepted = load_accepted()
        self.accepted_count: Dict[str, int] = {}
        self.today = self.ctx.get("today") or date.today()

        tools = {t: which(t) for t in TOOLS}
        for tool, path in tools.items():
            if not path:
                result.signals.append(Signal(
                    kind="security_tool_missing", severity="medium", source=self.name,
                    title="Security scanner missing: {}".format(tool),
                    detail="Without {} part of the security checks does not run, "
                           "and the silence would look like a clean portfolio.".format(tool),
                    action="brew install {}".format(tool),
                ))
        self.tools = {t: p for t, p in tools.items() if p}

        projects = [p for p in self.ctx["projects"] if p.get("status") != "archived"]
        archived = {normalize_repo(p.repo) for p in self.ctx["projects"]
                    if p.repo and p.get("status") == "archived"}
        by_repo = {normalize_repo(p.repo): p for p in projects if p.repo}

        roots = rules.get("discovery", {}).get("local_roots", [])
        for root in (os.path.expanduser(r) for r in roots):
            if not os.path.isdir(root):
                continue
            for entry in sorted(os.listdir(root)):
                path = os.path.join(root, entry)
                if entry.startswith(".") or not os.path.isdir(os.path.join(path, ".git")):
                    continue
                origin = repo_from_remote(self._git_origin(path))
                key = normalize_repo(origin) if origin else None
                if key in archived:
                    continue
                project = by_repo.get(key)
                self._scan(result, path, entry, project, origin)

        for name, count in sorted(self.accepted_count.items()):
            result.signals.append(Signal(
                kind="security_accepted", severity="info", source=self.name,
                project=name,
                title="{} accepted security findings".format(count),
                detail="Judged once and filed with their reason in "
                       "security/accepted.yaml: they stay visible, not as problems.",
                value=float(count),
            ))

        self._reviews(result, cfg)
        self._site_scans(result, cfg)
        # The same rule on the same resource can come from two Terraform roots
        # or two manifests: one problem, one signal.
        unique = {}
        for signal in result.signals:
            unique.setdefault(signal.id, signal)
        result.signals = list(unique.values())
        return result

    # --- level 1 -------------------------------------------------------------

    @staticmethod
    def _git_origin(path: str) -> str:
        proc = subprocess.run(["git", "-C", path, "remote", "get-url", "origin"],
                              capture_output=True, text=True)
        return proc.stdout.strip() if proc.returncode == 0 else ""

    def _scan(self, result, path, folder, project, origin):
        pname = project["name"] if project else None
        names = (pname, folder)
        label = pname or folder

        def emit(kind, severity, tool, rule, file, title, detail, action, url=""):
            if rule in self.ignore:
                return
            if is_accepted(self.accepted, names, tool, rule, file):
                self.accepted_count[label] = self.accepted_count.get(label, 0) + 1
                return
            result.signals.append(Signal(
                kind=kind, severity=severity, source=self.name, project=pname,
                title=title, detail=detail, action=action, url=url))

        for tool, scanner in (("osv-scanner", self._osv), ("gitleaks", self._gitleaks),
                              ("semgrep", self._semgrep), ("trivy", self._trivy)):
            if tool not in self.tools:
                continue
            try:
                scanner(path, folder, origin, emit)
            except subprocess.TimeoutExpired:
                result.errors.append("security: {} timed out on {}".format(tool, folder))
            except (OSError, ValueError, KeyError) as exc:
                result.errors.append("security: {} failed on {} ({})".format(
                    tool, folder, type(exc).__name__))

    def _dependabot_ids(self, origin: str) -> Set[str]:
        if not origin:
            return set()
        alerts = _gh("repos/{}/dependabot/alerts?per_page=100".format(origin))
        ids = set()
        for alert in alerts if isinstance(alerts, list) else []:
            if alert.get("state") == "fixed":
                continue  # osv still finds it: GitHub is not showing it any more
            adv = alert.get("security_advisory", {})
            ids.add(adv.get("ghsa_id"))
            ids.update(i.get("value") for i in adv.get("identifiers", []))
        ids.discard(None)
        return ids

    def _osv(self, path, folder, origin, emit):
        known = self._dependabot_ids(origin)
        with tempfile.TemporaryDirectory() as tmp:
            cmd = [self.tools["osv-scanner"], "scan", "source", "-r", "--no-resolve",
                   "--x-exclude", "node_modules", "--x-exclude", ".venv",
                   "--format", "json"]
            for i, venv in enumerate(self._venvs(path)):
                pins = venv_packages(venv)
                if not pins:
                    continue
                # osv-scanner recognises the format by the file name.
                lock = os.path.join(tmp, "venv{}-requirements.txt".format(i))
                with open(lock, "w") as fh:
                    fh.write("\n".join(pins))
                cmd += ["-L", lock]
            proc = _run(cmd + [path])
        if proc.returncode not in (0, 1, 128):  # 1 = found, 128 = no package source
            raise ValueError("exit {}".format(proc.returncode))
        if not proc.stdout.strip():
            return
        for res in json.loads(proc.stdout).get("results", []):
            source = res.get("source", {}).get("path", "")
            where = (os.path.relpath(source, path) if source.startswith(path)
                     else "installed Python environment (.venv)")
            for pkg in res.get("packages", []):
                vulns = [v for v in pkg.get("vulnerabilities", [])
                         if v["id"] not in known
                         and not known.intersection(v.get("aliases", []))]
                if not vulns:
                    continue
                ids = {v["id"] for v in vulns}
                scores = [g.get("max_severity") for g in pkg.get("groups", [])
                          if ids.intersection(g.get("ids", []))]
                severity = max((cvss_severity(s) for s in scores),
                               key=["low", "medium", "high", "critical"].index,
                               default="medium")
                name = pkg["package"]["name"]
                version = pkg["package"]["version"]
                emit("vulnerable_dependency", severity, "osv-scanner", name, where,
                     "Vulnerable dependency in {}: {} {}".format(folder, name, version),
                     "{} ({}). Advisories: {}. Dependabot does not see it: it is an "
                     "indirect dependency or an installed environment.".format(
                         where, pkg["package"].get("ecosystem", ""),
                         ", ".join(sorted(ids))),
                     "Update {} to the first fixed version and rerun the tests".format(name),
                     "https://osv.dev/vulnerability/{}".format(sorted(ids)[0]))

    @staticmethod
    def _venvs(path: str) -> List[str]:
        found = []
        for dirpath, dirnames, filenames in os.walk(path):
            depth = dirpath[len(path):].count(os.sep)
            dirnames[:] = [d for d in dirnames
                           if d not in ("node_modules", ".git") and depth < 2]
            if "pyvenv.cfg" in filenames:
                found.append(dirpath)
                dirnames[:] = []
        return sorted(found)

    def _gitleaks(self, path, folder, origin, emit):
        with tempfile.TemporaryDirectory() as tmp:
            report = os.path.join(tmp, "report.json")
            proc = _run([self.tools["gitleaks"], "git", path, "--redact", "--no-banner",
                         "--log-level", "error", "--report-format", "json",
                         "--report-path", report])
            if proc.returncode not in (0, 1):
                raise ValueError("exit {}".format(proc.returncode))
            with open(report) as fh:
                findings = json.load(fh) or []
        for f in findings:
            # Never Match or Secret: rule, file, commit only.
            emit("secret_in_history", "high", "gitleaks", f["RuleID"], f["File"],
                 "Possible secret in the git history of {}: {} in {}".format(
                     folder, f["RuleID"], f["File"]),
                 "Commit {} of {}, line {}. It stays in the history even if the "
                 "file no longer holds it today.".format(
                     f["Commit"][:8], f.get("Date", "")[:10], f.get("StartLine")),
                 "If it is a real secret: revoke it now, then consider rewriting "
                 "the history. If it is a false positive: security/accepted.yaml")

    def _semgrep(self, path, folder, origin, emit):
        proc = _run([self.tools["semgrep"], "scan", "--config", "p/default",
                     "--metrics=off", "--quiet", "--json", "--severity", "ERROR", path])
        if proc.returncode not in (0, 1):
            raise ValueError("exit {}".format(proc.returncode))
        grouped: Dict[Tuple[str, str], List[Dict]] = {}
        for r in json.loads(proc.stdout).get("results", []):
            rel = os.path.relpath(r["path"], path) if os.path.isabs(r["path"]) else r["path"]
            grouped.setdefault((r["check_id"], rel), []).append(r)
        for (check, rel), hits in sorted(grouped.items()):
            rule = check.split(".")[-1]
            lines = ", ".join(str(h["start"]["line"]) for h in hits)
            emit("code_finding", "medium", "semgrep", rule, rel,
                 "Risky code in {}: {} ({})".format(folder, rule, rel),
                 "{} Lines: {}.".format(hits[0]["extra"].get("message", "")[:300], lines),
                 "Check it in context: if it is real fix it, otherwise add it to "
                 "security/accepted.yaml with the reason",
                 "https://semgrep.dev/r/{}".format(check))

    def _trivy(self, path, folder, origin, emit):
        proc = _run([self.tools["trivy"], "config", "--quiet", "--format", "json",
                     "--severity", "HIGH,CRITICAL", path])
        if proc.returncode != 0:
            raise ValueError("exit {}".format(proc.returncode))
        for res in json.loads(proc.stdout or "{}").get("Results", []) or []:
            target = res.get("Target", "")
            for m in res.get("Misconfigurations", []) or []:
                if m.get("Status") != "FAIL" or m.get("Severity") not in TRIVY_SEVERITY:
                    continue
                resource = m.get("CauseMetadata", {}).get("Resource", "")
                emit("config_finding", TRIVY_SEVERITY[m["Severity"]], "trivy", m["ID"],
                     target,
                     "Risky configuration in {}: {} {}".format(
                         folder, m["ID"], resource or target),
                     "{} ({}, line {}).".format(
                         m.get("Title", ""), target,
                         m.get("CauseMetadata", {}).get("StartLine", "?")),
                     m.get("Resolution", "")[:200],
                     m.get("PrimaryURL", ""))

    # --- levels 2 and 3: manual, with a reminder ------------------------------

    def _due(self, result, kind, latest, every_days, title, detail, action):
        if latest and (self.today - latest[0]).days < every_days:
            return
        last = latest[0].isoformat() if latest else "never"
        result.signals.append(Signal(
            kind=kind, severity="medium", source=self.name, title=title,
            detail="{} Last: {}.".format(detail, last), action=action))

    def _reviews(self, result, cfg):
        # A review leaves a report (.md) and its findings (.json): the findings
        # file is the proof it was done.
        latest = latest_dated(REVIEWS_DIR, "*.json")
        self._due(result, "security_review_due", latest,
                  cfg.get("review_every_days", 30),
                  "Security review due",
                  "The AI code review (level 2) is overdue.",
                  "Dashboard, Security section: 'Copy the prompt' and paste it into a "
                  "Claude Code session opened in this repository")
        if latest:
            self._findings_file(result, latest[1], "review_finding", "review")

    def _site_scans(self, result, cfg):
        latest = latest_dated(SITE_SCANS_DIR)
        self._due(result, "site_scan_due", latest,
                  cfg.get("site_scan_every_days", 90),
                  "Site scan due",
                  "The passive scan of the live sites (level 3) is overdue.",
                  "Dashboard, Security section: 'Copy the command' and run it in a "
                  "terminal (Docker must be running)")
        if latest and os.path.isdir(latest[1]):
            for report in sorted(glob.glob(os.path.join(latest[1], "*.json"))):
                self._zap_report(result, report)

    def _findings_file(self, result, path, kind, origin):
        """A review writes [{project, severity, title, detail, file, action}]."""
        with open(path) as fh:
            findings = json.load(fh) or []
        for f in findings:
            project = f.get("project")
            if is_accepted(self.accepted, (project,), "review", f.get("title", ""),
                           f.get("file", "")):
                continue
            result.signals.append(Signal(
                kind=kind, severity=f.get("severity", "medium"), source=self.name,
                project=project,
                title="From the {}: {}".format(origin, f.get("title", "?")),
                detail="{} ({})".format(f.get("detail", ""), f.get("file", "")).strip(),
                action=f.get("action", "")))

    def _zap_report(self, result, path):
        with open(path) as fh:
            report = json.load(fh)
        for site in report.get("site", []):
            host = site.get("@host", "?")
            for alert in site.get("alerts", []):
                severity = ZAP_SEVERITY.get(str(alert.get("riskcode")))
                rule = str(alert.get("pluginid", ""))
                if not severity or rule in self.ignore:
                    continue
                if is_accepted(self.accepted, (host,), "zap", rule, ""):
                    continue
                result.signals.append(Signal(
                    kind="site_finding", severity=severity, source=self.name,
                    title="Site {}: {}".format(host, alert.get("name", "?")),
                    detail="Passive scan of {}: {} occurrences.".format(
                        os.path.basename(os.path.dirname(path)), alert.get("count", "?")),
                    action="See the report in {}".format(os.path.relpath(path, ROOT))))
