"""Deprecation inbox.

You paste the notice into inbox/*.md; this matches it against the real
component inventory and tells you which projects are actually affected.

That join is the part no vendor tool can do: Google knows what it is
deprecating, but only your registry knows what you are running.
"""

import glob
import os
import re
from datetime import date, datetime
from typing import Dict, List, Optional

import yaml

from collectors.base import Collector, CollectorResult
from core.models import Signal

INBOX_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "inbox")

FRONTMATTER = re.compile(r"^---\s*\n(.*?)\n---\s*\n(.*)$", re.DOTALL)


def _parse(path: str) -> Optional[Dict]:
    with open(path) as fh:
        raw = fh.read()
    match = FRONTMATTER.match(raw)
    if not match:
        return None
    meta = yaml.safe_load(match.group(1)) or {}
    meta["body"] = match.group(2).strip()
    meta["_file"] = os.path.basename(path)
    return meta


def _days_until(deadline) -> Optional[int]:
    if not deadline:
        return None
    if isinstance(deadline, date):
        d = deadline
    else:
        try:
            d = datetime.strptime(str(deadline), "%Y-%m-%d").date()
        except ValueError:
            return None
    return (d - date.today()).days


def _severity(days: Optional[int]) -> str:
    """Urgency is a function of the deadline, not of the announcement."""
    if days is None:
        return "medium"
    if days < 0:
        return "critical"
    if days <= 30:
        return "critical"
    if days <= 90:
        return "high"
    if days <= 180:
        return "medium"
    return "low"


class InboxCollector(Collector):
    name = "inbox"

    def collect(self) -> CollectorResult:
        result = CollectorResult()
        if not os.path.isdir(INBOX_DIR):
            return result

        components = self.ctx.get("components", [])

        for path in sorted(glob.glob(os.path.join(INBOX_DIR, "*.md"))):
            fname = os.path.basename(path)
            # Underscore prefix and the folder's own README are not notices.
            if fname.startswith("_") or fname.lower() == "readme.md":
                continue
            item = _parse(path)
            if item is None:
                result.errors.append(
                    "inbox: {} has no YAML frontmatter, skipped".format(
                        os.path.basename(path)))
                continue
            if str(item.get("status", "open")).lower() == "resolved":
                continue

            affected = self._match(item, components)
            days = _days_until(item.get("deadline"))
            self._emit(item, affected, days, result)

        return result

    def _match(self, item: Dict, components: List) -> List[str]:
        """Which projects run the deprecated thing?

        Explicit `projects:` in the frontmatter always wins. Otherwise
        match provider + service against the live inventory.
        """
        declared = item.get("projects")
        if declared:
            return list(declared)

        provider = str(item.get("provider", "")).lower()
        service = str(item.get("service", "")).lower()
        if not service:
            return []

        hits = set()
        for comp in components:
            if provider and comp.provider != provider:
                continue
            haystack = "{} {}".format(
                comp.service, " ".join(comp.tags.values())).lower()
            if service in haystack and comp.project:
                hits.add(comp.project)
        return sorted(hits)

    def _emit(self, item: Dict, affected: List[str], days: Optional[int],
              result: CollectorResult):
        title = item.get("title") or item["_file"]
        sev = _severity(days)
        when = ("passed {} days ago".format(-days) if days is not None and days < 0
                else "in {} days".format(days) if days is not None
                else "unknown")

        detail = item["body"][:500]
        action = item.get("action") or (
            "No fix defined yet: add an `action:` field "
            "to inbox/{}".format(item["_file"]))

        if not affected:
            # Worth keeping visible: it means either you are safe, or the
            # inventory does not yet cover that service.
            result.signals.append(Signal(
                kind="deprecation_unmatched", severity="info", source=self.name,
                title="{} - no project affected".format(title),
                detail="Deadline {}. No component in the inventory "
                       "matches `{}`. {}".format(
                           when, item.get("service", "?"), detail),
                value=float(days) if days is not None else None,
                action="If you know a project is affected, list it under "
                       "`projects:` in the inbox file",
                url=item.get("url", ""),
            ))
            return

        for project in affected:
            result.signals.append(Signal(
                kind="deprecation", severity=sev, source=self.name,
                project=project, title=title,
                detail="Deadline {}. {}".format(when, detail),
                value=float(days) if days is not None else None,
                action=action, url=item.get("url", ""),
            ))
