#!/usr/bin/env python3
"""Ephemeris entrypoint.

    python3 run.py                 full run, all collectors
    python3 run.py --only github   one collector (useful while iterating)
    python3 run.py --skip aws,gcp  offline run
    python3 run.py --no-build      collect only, don't render the artifact
    python3 run.py --demo          dashboard from examples/: no cloud, no tokens

Read-only by design: nothing here mutates a repo or a cloud resource.
Every finding carries a suggested action for you to run yourself.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.models import sort_signals  # noqa: E402
from core.registry import build_attribution_index, load_registry  # noqa: E402
from core.rules import apply_rules, load_rules  # noqa: E402
from core.snapshot import build_snapshot, write_snapshot  # noqa: E402

# Order matters: inbox runs last because it matches deprecations against
# the inventory the cloud collectors just built.
COLLECTORS = ["github", "cost_ledger", "gcp", "discovery", "hygiene", "security", "helpers",
              "uptime", "inbox", "local_env"]


def _load(name, ctx):
    if name == "github":
        from collectors.github import GitHubCollector
        return GitHubCollector(ctx)
    if name == "cost_ledger":
        from collectors.cost_ledger import CostLedgerCollector
        return CostLedgerCollector(ctx)
    if name == "gcp":
        from collectors.gcp import GCPCollector
        return GCPCollector(ctx)
    if name == "discovery":
        from collectors.discovery import DiscoveryCollector
        return DiscoveryCollector(ctx)
    if name == "hygiene":
        from collectors.hygiene import HygieneCollector
        return HygieneCollector(ctx)
    if name == "security":
        from collectors.security import SecurityCollector
        return SecurityCollector(ctx)
    if name == "helpers":
        from collectors.helpers import HelpersCollector
        return HelpersCollector(ctx)
    if name == "uptime":
        from collectors.uptime import UptimeCollector
        return UptimeCollector(ctx)
    if name == "local_env":
        from collectors.local_env import LocalEnvCollector
        return LocalEnvCollector(ctx)
    if name == "inbox":
        from collectors.inbox import InboxCollector
        return InboxCollector(ctx)
    raise ValueError("unknown collector: {}".format(name))


EXAMPLES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples")


def demo() -> int:
    """Builds the dashboard from the invented portfolio in examples/. Reads only
    committed files: no collector runs, nothing is called, nothing is written
    outside dist/."""
    from artifact.build import build
    snapshots = os.path.join(EXAMPLES, "snapshots")
    files = sorted(f for f in os.listdir(snapshots) if f.endswith(".json")) \
        if os.path.isdir(snapshots) else []
    if not files:
        print("No demo data: run .venv/bin/python scripts/make_demo.py first.")
        return 1
    out = build(latest=os.path.join(snapshots, files[-1]), snapshot_dir=snapshots,
                reviews_dir=os.path.join(EXAMPLES, "security", "reviews"),
                scans_dir=os.path.join(EXAMPLES, "security", "site-scans"),
                todo=os.path.join(EXAMPLES, "TODO.md"), demo=True)
    print("demo dashboard ({} days of invented data): {}".format(
        len(files), os.path.relpath(out)))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Ephemeris - project portfolio check")
    parser.add_argument("--only", help="comma-separated collectors to run")
    parser.add_argument("--skip", help="comma-separated collectors to skip")
    parser.add_argument("--no-build", action="store_true",
                        help="skip artifact rendering")
    parser.add_argument("--demo", action="store_true",
                        help="build the dashboard from examples/ (no cloud, no tokens)")
    args = parser.parse_args()

    if args.demo:
        return demo()

    selected = COLLECTORS
    if args.only:
        selected = [c.strip() for c in args.only.split(",")]
    if args.skip:
        skip = {c.strip() for c in args.skip.split(",")}
        selected = [c for c in selected if c not in skip]

    projects = load_registry()
    if not projects:
        print("No projects in registry/. Copy registry/_template.yaml and start there.")
        return 1

    rules = load_rules()
    ctx = {
        "projects": projects,
        "index": build_attribution_index(projects),
        "rules": rules,
        "components": [],
    }

    components, signals, costs, errors = [], [], [], []

    for name in selected:
        print("  -> {}".format(name), flush=True)
        result = _load(name, ctx).run()
        components += result.components
        signals += result.signals
        costs += result.costs
        errors += result.errors
        # Make the inventory visible to later collectors (inbox needs it).
        ctx["components"] = components
        for err in result.errors:
            print("     ! {}".format(err))

    signals += apply_rules(projects, components, costs, rules)
    signals = sort_signals(signals)

    snapshot = build_snapshot(projects, components, signals, costs, errors)
    path = write_snapshot(snapshot, complete=set(selected) >= set(COLLECTORS))

    t = snapshot["totals"]
    print("\n{} projects | {} components ({} orphans) | {} signals | {:.2f} USD".format(
        t["projects"], t["components"], t["orphans"], t["signals"], t["month_cost"]))
    print("snapshot: {}".format(os.path.relpath(path)))

    if not args.no_build:
        from artifact.build import build
        out = build()
        print("artifact: {}".format(os.path.relpath(out)))

    return 0


if __name__ == "__main__":
    sys.exit(main())
