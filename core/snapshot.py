"""Snapshot persistence.

Git is the time-series database. One JSON per run, committed; trends come
from diffing snapshots. At this scale that beats standing up a datastore -
and it would be ironic for a tool built to catch forgotten infrastructure
to drag its own along.
"""

import json
import os
from collections import defaultdict
from datetime import date, datetime, timezone
from typing import Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(__file__))
SNAPSHOT_DIR = os.path.join(ROOT, "data", "snapshots")
LATEST = os.path.join(ROOT, "data", "latest.json")


def build_snapshot(projects, components, signals, costs, errors) -> Dict:
    """Assembles the single document every artifact view queries."""
    month = max((c.month for c in costs), default="")
    by_project_cost = defaultdict(float)
    for c in costs:
        if c.month == month:
            by_project_cost[c.project or "__orphan__"] += c.amount

    signal_counts = defaultdict(int)
    for s in signals:
        signal_counts[s.severity] += 1
        if s.project:
            signal_counts["project:" + s.project] += 1

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "date": date.today().isoformat(),
        "current_month": month,
        "projects": [dict(p) for p in projects],
        "components": [c.to_dict() for c in components],
        "signals": [s.to_dict() for s in signals],
        "costs": [c.to_dict() for c in costs],
        "errors": errors,
        "totals": {
            "projects": len(projects),
            "components": len(components),
            "orphans": sum(1 for c in components if c.is_orphan),
            "signals": len(signals),
            "month_cost": round(sum(by_project_cost.values()), 2),
            "by_severity": {k: v for k, v in signal_counts.items()
                            if not k.startswith("project:")},
        },
    }


def previous_snapshot() -> Optional[Dict]:
    """Most recent snapshot before today, for trend comparisons."""
    if not os.path.isdir(SNAPSHOT_DIR):
        return None
    files = sorted(f for f in os.listdir(SNAPSHOT_DIR) if f.endswith(".json"))
    today = date.today().isoformat() + ".json"
    files = [f for f in files if f != today]
    if not files:
        return None
    with open(os.path.join(SNAPSHOT_DIR, files[-1])) as fh:
        return json.load(fh)


def write_snapshot(snapshot: Dict, complete: bool = True) -> str:
    """A partial run (--only, --skip) updates the page only: written to the day's
    snapshot, it would replace the full one with zeros."""
    os.makedirs(SNAPSHOT_DIR, exist_ok=True)
    path = os.path.join(SNAPSHOT_DIR, "{}.json".format(snapshot["date"]))
    if complete:
        with open(path, "w") as fh:
            json.dump(snapshot, fh, indent=2, sort_keys=True, default=str)
    with open(LATEST, "w") as fh:
        json.dump(snapshot, fh, indent=2, sort_keys=True, default=str)
    return path if complete else LATEST


def load_history(limit: int = 26, directory: str = SNAPSHOT_DIR) -> List[Dict]:
    """Compact per-run history for the trend chart."""
    if not os.path.isdir(directory):
        return []
    files = sorted(f for f in os.listdir(directory) if f.endswith(".json"))
    out = []
    for fname in files[-limit:]:
        with open(os.path.join(directory, fname)) as fh:
            snap = json.load(fh)
        out.append({
            "date": snap.get("date"),
            "month_cost": snap.get("totals", {}).get("month_cost", 0),
            "components": snap.get("totals", {}).get("components", 0),
            "orphans": snap.get("totals", {}).get("orphans", 0),
            "signals": snap.get("totals", {}).get("signals", 0),
        })
    return out
