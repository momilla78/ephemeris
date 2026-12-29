"""Rule engine.

Collectors report facts; rules turn facts into judgements. Keeping the
two apart is what lets a new collector arrive without any rule changing,
and a threshold move without any collector changing.
"""

import os
from collections import defaultdict
from datetime import date
from typing import Dict, List

import yaml

from core.models import Component, CostPoint, Signal

RULES_PATH = os.path.join(
    os.path.dirname(os.path.dirname(__file__)), "rules", "rules.yaml")


def load_rules() -> Dict:
    with open(RULES_PATH) as fh:
        return yaml.safe_load(fh) or {}


def apply_rules(projects, components: List[Component],
                costs: List[CostPoint], rules: Dict) -> List[Signal]:
    signals = []
    signals += _orphans(components, rules)
    signals += _untagged(components, rules)
    signals += _dormant_spend(projects, costs, rules)
    signals += _unexplained_spend(projects, costs, rules)
    signals += _cost_spikes(costs, rules)
    signals += _budget(costs, rules)
    return signals


def _cost_meta(projects) -> Dict[str, Dict]:
    """project name -> its registry `cost` block, defaulted."""
    out = {}
    for p in projects:
        block = p.get("cost") or {}
        out[p["name"]] = {
            "explanation": (block.get("explanation") or "").strip(),
            "floor": block.get("expected_floor_monthly"),
        }
    return out


def _current_month(costs: List[CostPoint]) -> str:
    return max((c.month for c in costs), default="")


def _orphans(components: List[Component], rules: Dict) -> List[Signal]:
    cfg = rules.get("orphans", {})
    ignore = set(cfg.get("ignore_services", []))

    grouped = defaultdict(list)
    for comp in components:
        if comp.is_orphan and comp.service not in ignore:
            grouped[(comp.provider, comp.service, comp.account)].append(comp)

    out = []
    for (provider, service, account), comps in sorted(grouped.items()):
        out.append(Signal(
            kind="orphan_resource", severity=cfg.get("severity", "high"),
            source="rules",
            title="Orphaned {} resources in {}".format(service, account or provider),
            detail="{} resources not attributable to any registry project, neither "
                   "by account nor by Project tag. Examples: {}".format(
                       len(comps), ", ".join(c.resource_id for c in comps[:3])),
            value=float(len(comps)),
            action="Tag them with Project, or add account {} to a file in "
                   "registry/, or shut them down".format(account),
        ))
    return out


def _untagged(components: List[Component], rules: Dict) -> List[Signal]:
    """Attributed but missing the tags that keep costs aggregable."""
    required = set(rules.get("hygiene", {}).get("required_tags", []))
    if not required:
        return []

    by_project = defaultdict(set)
    counts = defaultdict(int)
    for comp in components:
        if comp.provider != "aws" or not comp.project:
            continue
        missing = required - set(comp.tags)
        if missing:
            by_project[comp.project] |= missing
            counts[comp.project] += 1

    return [Signal(
        kind="missing_tags", severity="low", source="rules", project=project,
        title="{} resources without required tags".format(counts[project]),
        detail="Missing tags: {}".format(", ".join(sorted(missing))),
        value=float(counts[project]),
        action="Apply the convention tags ({}) to keep costs aggregable "
               "in Cost Explorer".format(", ".join(sorted(required))),
    ) for project, missing in sorted(by_project.items())]


def _dormant_spend(projects, costs: List[CostPoint], rules: Dict) -> List[Signal]:
    """The core finding: you are paying for something you are not using."""
    threshold = rules.get("cost", {}).get("dormant_project_monthly", 1.0)
    month = _current_month(costs)
    if not month:
        return []

    status = {p["name"]: p.get("status") for p in projects}
    kill = {p["name"]: p.get("kill_switch", "") for p in projects}
    meta = _cost_meta(projects)

    totals = defaultdict(float)
    for c in costs:
        if c.month == month and c.project:
            totals[c.project] += c.amount

    out = []
    for project, amount in sorted(totals.items(), key=lambda kv: -kv[1]):
        if status.get(project) not in ("dormant", "archived"):
            continue
        if amount < threshold:
            continue
        detail = ("The project is declared {} but spent {:.2f} USD in "
                  "{}.".format(status.get(project), amount, month))
        # A declared explanation does not make the spend disappear, but it
        # does change what the reader should do about it: weigh a decision
        # already taken, rather than investigate an unknown.
        explanation = meta.get(project, {}).get("explanation")
        severity = "high"
        if explanation:
            severity = "medium"
            detail += " Spend explained in the registry: {}".format(explanation)
        out.append(Signal(
            kind="dormant_spend", severity=severity, source="rules",
            project=project,
            title="Spend on a project declared {}".format(status.get(project)),
            detail=detail,
            value=amount,
            action=kill.get(project) or "No kill_switch defined: "
                   "add one to registry/{}.yaml".format(project),
        ))
    return out


def _unexplained_spend(projects, costs: List[CostPoint],
                       rules: Dict) -> List[Signal]:
    """Spend nobody has written down a reason for.

    A stopped project that keeps billing is not automatically waste, and
    no collector can tell the two cases apart - the difference is a
    decision someone made, and it lives nowhere in the cloud API.

    A typical case: a dev instance stopped every evening on purpose, which
    keeps an Elastic IP and a root volume allocated so that the address and
    the disk survive the stop. Read as a bare number that looks like waste;
    read with the decision attached it is the price of starting on demand.
    Releasing the address, the obvious "saving", can break whatever resolves
    through it - a CloudFront origin, for instance.

    So this rule does not judge the amount. It asks whether an amount
    worth noticing has an explanation in the registry, and says so when it
    does not. Silence afterwards is meaningful: it means a human decided.
    """
    cfg = rules.get("cost", {})
    threshold = cfg.get("explain_above_monthly", 0)
    month = _current_month(costs)
    if not threshold or not month:
        return []

    meta = _cost_meta(projects)
    status = {p["name"]: p.get("status") for p in projects}

    totals = defaultdict(float)
    for c in costs:
        if c.month == month and c.project:
            totals[c.project] += c.amount

    out = []
    for project, amount in sorted(totals.items(), key=lambda kv: -kv[1]):
        if amount < threshold:
            continue
        # Dormant and archived spend is already a finding of its own, with a
        # harsher severity. Reporting it twice would only dilute that one.
        if status.get(project) in ("dormant", "archived"):
            continue
        if meta.get(project, {}).get("explanation"):
            continue
        out.append(Signal(
            kind="unexplained_spend", severity="info", source="rules",
            project=project,
            title="{:.2f} USD/month with no explanation in the registry".format(amount),
            detail="The project spends more than {:.2f} USD in {} and "
                   "registry/ does not say whether that is intended. Not an "
                   "accusation of waste: a question only you can answer, and "
                   "one that comes back at every cost review until the answer "
                   "is written down.".format(threshold, month),
            value=amount,
            action="Fill in cost.explanation (and cost.expected_floor_monthly "
                   "if there is a fixed floor) in the project's registry file",
        ))
    return out


def _cost_spikes(costs: List[CostPoint], rules: Dict,
                 today: date = None) -> List[Signal]:
    """The latest month against the one before it.

    During the first week it also compares the two months before the latest:
    a charge that landed after a month's last run is only visible then.
    """
    months = sorted({c.month for c in costs})
    if len(months) < 2:
        return []
    pairs = [(months[-2], months[-1])]
    if len(months) > 2 and (today or date.today()).day <= 7:
        pairs.append((months[-3], months[-2]))
    return [s for prev, cur in pairs for s in _spikes_between(costs, rules, prev, cur)]


def _spikes_between(costs: List[CostPoint], rules: Dict,
                    prev_month: str, this_month: str) -> List[Signal]:
    cfg = rules.get("cost", {})
    ratio = cfg.get("spike_ratio", 1.5)
    floor = cfg.get("spike_min_amount", 2.0)
    new_floor = cfg.get("new_spend_min_amount", 5.0)

    prev, cur = defaultdict(float), defaultdict(float)
    for c in costs:
        key = c.project or "(orphan) {}".format(c.account)
        if c.month == prev_month:
            prev[key] += c.amount
        elif c.month == this_month:
            cur[key] += c.amount

    out = []
    for key, amount in sorted(cur.items(), key=lambda kv: -kv[1]):
        before = prev.get(key, 0.0)
        if before <= 0:
            # Nothing to divide by, but spend that was not there is the clearest spike.
            if amount >= new_floor:
                out.append(Signal(
                    kind="cost_spike", severity="high", source="rules",
                    project=key if not key.startswith("(orphan)") else None,
                    title="New spend on {} in {}".format(key, this_month),
                    detail="{}: 0 USD -> {}: {:.2f} USD".format(prev_month, this_month, amount),
                    value=amount, action="Check that the new resource is wanted"))
            continue
        if amount < floor or amount / before < ratio:
            continue
        # No figure in the title: it is part of the signal id, and a month in
        # progress grows daily, which would send the same alert every morning.
        out.append(Signal(
            kind="cost_spike", severity="high", source="rules",
            project=key if not key.startswith("(orphan)") else None,
            title="Sharp spend increase on {} in {}".format(key, this_month),
            detail="{}: {:.2f} USD -> {}: {:.2f} USD (+{:.0f}%)".format(
                prev_month, before, this_month, amount,
                (amount / before - 1) * 100),
            value=amount - before,
            action="Check what changed: a new resource, traffic, an annual "
                   "renewal or the end of a free tier",
        ))
    return out


def _budget(costs: List[CostPoint], rules: Dict) -> List[Signal]:
    budget = rules.get("cost", {}).get("portfolio_monthly_budget", 0)
    month = _current_month(costs)
    if not budget or not month:
        return []

    total = sum(c.amount for c in costs if c.month == month)
    if total <= budget:
        return []

    return [Signal(
        kind="over_budget", severity="critical", source="rules",
        title="Portfolio over budget in {}".format(month),
        detail="{:.2f} USD against a budget of {:.2f}, all providers.".format(total, budget),
        value=total - budget,
        action="Review the most expensive items in the Costs section",
    )]
