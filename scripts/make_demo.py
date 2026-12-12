#!/usr/bin/env python3
"""Generates the offline demo: examples/snapshots/, one snapshot per day.

    .venv/bin/python scripts/make_demo.py

The portfolio in examples/registry/ is invented, and so is every figure here.
What is real is the pipeline: each simulated day runs the actual collectors and
rules over fake inputs - a data.json shaped like the Cost Ledger Lambda's, and
stand-ins for the GitHub API, TLS and the scanners - so every signal text comes
from the code that would produce it in a real run. No network, no credentials.

Deterministic: same code, same output. Run it again after changing a collector
or a rule, and commit the result.

The 60 days tell the story the README walks through:
  - harbor-vpn is dormant and keeps billing, with the reason written down
  - quiz-night is archived but left a bucket, a snapshot and a DNS delegation
  - side-quest: an account nobody registered appears on 2026-11-20
  - atlas-ingest: a Glue crawler loops from 2026-12-03 (cost spike)
  - lumen-notes runs on GCP with no billing export ("a zero is not an answer")
  - a CVE dismissed without a reason, a deprecation coming due, a certificate
    close to expiry, an AI review finding and a passive site scan
"""

import base64
import calendar
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import collectors.cost_ledger as cost_ledger  # noqa: E402
import collectors.github as github  # noqa: E402
import collectors.inbox as inbox  # noqa: E402
import collectors.security as security  # noqa: E402
import collectors.uptime as uptime  # noqa: E402
import core.rules as rules_engine  # noqa: E402
from collectors.base import CollectorResult  # noqa: E402
from collectors.gcp import GCPCollector  # noqa: E402
from core.models import Component, sort_signals  # noqa: E402
from core.registry import build_attribution_index, load_registry  # noqa: E402
from core.snapshot import build_snapshot  # noqa: E402

EXAMPLES = os.path.join(ROOT, "examples")
REGISTRY = os.path.join(EXAMPLES, "registry")
OUT_DIR = os.path.join(EXAMPLES, "snapshots")
REVIEWS = os.path.join(EXAMPLES, "security", "reviews")
SCANS = os.path.join(EXAMPLES, "security", "site-scans")

END = date(2026, 12, 12)
DAYS = 60

TAGS = {"Environment": "prod", "Owner": "platform-team", "ManagedBy": "terraform"}

# project -> (account, region, [(arn suffix, tags override)])
INVENTORY = {
    "northwind-shop": ("111122223333", "eu-central-1", [
        "cloudfront::{a}:distribution/E2SHOPDEMO",
        "s3:::northwind-shop-site",
        "s3:::northwind-shop-assets",
        "apigateway:{r}::/restapis/shopapi",
        "lambda:{r}:{a}:function:checkout",
        "lambda:{r}:{a}:function:orders-worker",
        "lambda:{r}:{a}:function:image-resize",
        "dynamodb:{r}:{a}:table/orders",
        "dynamodb:{r}:{a}:table/carts",
        "cognito-idp:{r}:{a}:userpool/shop-customers",
        "sqs:{r}:{a}:orders-queue",
        "sqs:{r}:{a}:orders-dlq",
        "ses:{r}:{a}:identity/example.com",
        "route53:::hostedzone/ZSHOPDEMO",
    ]),
    "atlas-ingest": ("222233334444", "eu-west-1", [
        "events:{r}:{a}:rule/nightly-ingest",
        "states:{r}:{a}:stateMachine:ingest",
        "glue:{r}:{a}:job/normalize",
        "glue:{r}:{a}:crawler/raw-zone",
        "s3:::atlas-raw-zone",
        "s3:::atlas-curated-zone",
        "athena:{r}:{a}:workgroup/analytics",
    ]),
    "pocket-chat": ("333344445555", "us-east-1", [
        "lambda:{r}:{a}:function:chat-handler",
        "lambda:{r}:{a}:function:history-export",
        "apigateway:{r}::/restapis/chatapi",
        "dynamodb:{r}:{a}:table/conversations",
        "bedrock:{r}:{a}:guardrail/chat-guard",
        "logs:{r}:{a}:log-group:/aws/lambda/chat-handler",
    ]),
    "harbor-vpn": ("555566667777", "eu-south-1", [
        "ec2:{r}:{a}:instance/i-0harborvpn",
        "ec2:{r}:{a}:volume/vol-0harborroot",
        "ec2:{r}:{a}:elastic-ip/eipalloc-0harbor",
        "ec2:{r}:{a}:security-group/sg-0harbor",
    ]),
    "quiz-night": ("666677778888", "eu-central-1", [
        "s3:::quiz-night-uploads",
        "rds:{r}:{a}:snapshot:quiz-final",
        "lambda:{r}:{a}:function:scorer",
    ]),
}
# Created by hand in a console, never tagged: the missing_tags rule finds them.
UNTAGGED = {"arn:aws:logs:us-east-1:333344445555:log-group:/aws/lambda/chat-handler",
            "arn:aws:lambda:us-east-1:333344445555:function:history-export"}

SIDE_QUEST_ACCOUNT = "444455556666"
SIDE_QUEST_FROM = date(2026, 11, 20)
SPIKE_FROM = date(2026, 12, 3)
CVE_FROM = date(2026, 12, 8)
DISMISSED_FROM = date(2026, 11, 5)
CERT_EXPIRES = date(2026, 12, 28)

# Full-month USD rates by Cost Explorer service name.
RATES = {
    "northwind-shop": {"Amazon CloudFront": 4.2, "Amazon Simple Storage Service": 2.1,
                       "Amazon API Gateway": 5.8, "AWS Lambda": 2.6,
                       "Amazon DynamoDB": 8.9, "Amazon Cognito": 1.0,
                       "Amazon Simple Queue Service": 0.4,
                       "Amazon Simple Email Service": 1.2, "Amazon Route 53": 1.5},
    "atlas-ingest": {"AWS Glue": 9.5, "Amazon Athena": 2.4,
                     "Amazon Simple Storage Service": 3.1, "AWS Step Functions": 0.9,
                     "Amazon EventBridge": 0.1},
    "pocket-chat": {"Amazon Bedrock": 7.5, "AWS Lambda": 0.8,
                    "Amazon API Gateway": 0.6, "Amazon DynamoDB": 0.5},
    "harbor-vpn": {"EC2 - Other": 1.9, "Amazon Virtual Private Cloud": 3.65},
    "quiz-night": {"Amazon Simple Storage Service": 1.3,
                   "Amazon Relational Database Service": 2.8},
}
SIDE_QUEST_RATES = {"Amazon Elastic Compute Cloud - Compute": 15.2, "EC2 - Other": 1.6}
GLUE_LOOP_PER_DAY = 3.0

PUSHED_DAYS_AGO = {"northwind-shop": 2, "lumen-notes": 6, "atlas-ingest": 1,
                   "pocket-chat": 4, "harbor-vpn": 140}

GOOD_README = """# {name}

{name} is a small service. It provides an API and a web front end.

## Setup
Clone the repository, then install the dependencies: pip install -r requirements.txt

## Usage
Run it locally with python app.py.

## Configuration
Copy .env.example to .env and set the environment variables.

## Architecture
Components and stack are described in docs/.

## Deploy
Deployed to AWS with terraform, production and staging.

## Tests
pytest, unit and integration.

## Known limitations
See the TODO list. Changelog in CHANGELOG.md, one release per version.
"""


def month_key(day: date) -> str:
    return day.strftime("%Y-%m")


def month_start(day: date) -> date:
    return day.replace(day=1)


def previous_month(day: date) -> date:
    return (month_start(day) - timedelta(days=1)).replace(day=1)


def side_quest_active(day: date) -> bool:
    return day >= SIDE_QUEST_FROM


def spend(project: str, service: str, first: date, last: date) -> float:
    """USD spent on [first, last], both included."""
    rates = SIDE_QUEST_RATES if project == "side-quest" else RATES[project]
    total = 0.0
    d = first
    while d <= last:
        if project != "side-quest" or side_quest_active(d):
            dim = calendar.monthrange(d.year, d.month)[1]
            total += rates[service] / dim
            if project == "atlas-ingest" and service == "AWS Glue" and d >= SPIKE_FROM:
                total += GLUE_LOOP_PER_DAY
        d += timedelta(days=1)
    return round(total, 2)


def per_project(first: date, last: date):
    rows = []
    for name, (account, _, _) in INVENTORY.items():
        services = [{"service": s, "amount": spend(name, s, first, last)} for s in RATES[name]]
        rows.append({"account_id": account, "project": name,
                     "mtd_total": round(sum(s["amount"] for s in services), 2),
                     "services": [s for s in services if s["amount"] > 0]})
    services = [{"service": s, "amount": spend("side-quest", s, first, last)}
                for s in SIDE_QUEST_RATES]
    services = [s for s in services if s["amount"] > 0]
    if services:
        rows.append({"account_id": SIDE_QUEST_ACCOUNT, "project": "side-quest-sandbox",
                     "mtd_total": round(sum(s["amount"] for s in services), 2),
                     "services": services})
    return rows


def ledger_data(day: date) -> dict:
    """What the Cost Ledger Lambda would have published that morning."""
    this = month_start(day)
    closed = []
    for start in (previous_month(day), previous_month(previous_month(day))):
        end = this - timedelta(days=1) if start == previous_month(day) else \
            previous_month(day) - timedelta(days=1)
        closed.append({"month_start": start.isoformat(), "per_project": per_project(start, end)})
    current = per_project(this, day)
    mtd = round(sum(r["mtd_total"] for r in current), 2)
    dim = calendar.monthrange(day.year, day.month)[1]

    resources = {}
    for name, (account, region, arns) in INVENTORY.items():
        resources[name] = []
        for suffix in arns:
            arn = "arn:aws:" + suffix.format(a=account, r=region)
            tags = {} if arn in UNTAGGED else dict(TAGS, Project=name)
            resources[name].append({"arn": arn, "type": suffix.split(":")[0], "tags": tags})

    org = {account: {"name": name, "status": "ACTIVE"}
           for name, (account, _, _) in INVENTORY.items()}
    if side_quest_active(day):
        org[SIDE_QUEST_ACCOUNT] = {"name": "side-quest-sandbox", "status": "ACTIVE"}

    dns = {name: {"zones": []} for name in INVENTORY}
    # quiz-night's zone is gone, its delegation in the parent zone is not.
    dns["northwind-shop"] = {"zones": [{"name": "example.com.", "records": [
        {"name": "example.com.", "values": ["ns-1.awsdns-shop.example.", "ns-2.awsdns-shop.example."]},
        {"name": "quiz.example.com.", "values": ["ns-7.awsdns-quiz.example.", "ns-8.awsdns-quiz.example."]},
    ]}]}

    return {
        "generated_at": "{}T06:00:00+00:00".format(day.isoformat()),
        "accounts": {account: name for name, (account, _, _) in INVENTORY.items()},
        "cost": {"month_start": this.isoformat(), "mtd_total": mtd,
                 "forecast_total": round(mtd / day.day * dim, 2),
                 "per_project": current, "closed_months": closed},
        "resources": resources,
        "dns": dns,
        "org_accounts": org,
    }


def fake_github(day: date):
    """Stand-in for `gh api`: answers the few paths the collector asks for."""
    def _gh(path):
        repo = path.split("/")[1] + "/" + path.split("/")[2].split("?")[0]
        name = repo.split("/")[1]
        if path == "repos/" + repo:
            pushed = datetime.combine(day, datetime.min.time()) - timedelta(
                days=PUSHED_DAYS_AGO.get(name, 30))
            return {"pushed_at": pushed.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "html_url": "https://github.com/" + repo, "archived": False}
        if "/dependabot/alerts" in path:
            if "state=dismissed" in path:
                if name == "pocket-chat" and day >= DISMISSED_FROM:
                    return [{"dependency": {"package": {"name": "yaml-lite"}},
                             "dismissed_reason": None, "dismissed_comment": "",
                             "html_url": "https://github.com/{}/security/dependabot/3".format(repo)}]
                return []
            if "severity=high" in path and name == "northwind-shop" and day >= CVE_FROM:
                return [{"state": "open",
                         "dependency": {"package": {"name": "imgkit-demo"}},
                         "security_advisory": {"ghsa_id": "GHSA-demo-shop-0001",
                                               "summary": "Example advisory: crafted image "
                                                          "headers cause unbounded memory use."},
                         "html_url": "https://github.com/{}/security/dependabot/7".format(repo)}]
            return []
        if path.endswith("/readme"):
            body = "# atlas\nWIP" if name == "atlas-ingest" else GOOD_README.format(name=name)
            return {"content": base64.b64encode(body.encode()).decode()}
        if path.endswith("/contents/.env.example"):
            return None if name == "atlas-ingest" else {}
        return None
    return _gh


def fake_osv(cmd):
    """Stand-in for osv-scanner: one vulnerable pin in the scanned checkout."""
    report = {"results": [{"source": {"path": os.path.join(cmd[-1], "requirements.txt")},
                           "packages": [{
        "package": {"name": "csvkit-lite", "version": "1.2.0", "ecosystem": "PyPI"},
        "vulnerabilities": [{"id": "OSV-DEMO-2026-0001", "aliases": []}],
        "groups": [{"ids": ["OSV-DEMO-2026-0001"], "max_severity": "7.5"}]}]}]}
    return subprocess.CompletedProcess([], 1, json.dumps(report), "")


class SimDate(date):
    """date.today() for the rule engine, pinned to the simulated day."""
    current = END

    @classmethod
    def today(cls):
        return cls.current


def simulate(day: date, cfg: dict, empty_dir: str) -> dict:
    projects = load_registry(REGISTRY)
    ctx = {"projects": projects, "index": build_attribution_index(projects),
           "rules": cfg, "components": [], "today": day}
    result = CollectorResult()

    def add(part: CollectorResult):
        result.components += part.components
        result.signals += part.signals
        result.costs += part.costs
        result.errors += part.errors

    # AWS, through the real Cost Ledger collector reading a local data.json.
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        json.dump(ledger_data(day), fh)
        ledger_path = fh.name
    os.environ["EPHEMERIS_LEDGER_SOURCE"] = ledger_path
    cost_ledger._age_hours = lambda iso: 1.5  # published that morning
    try:
        add(cost_ledger.CostLedgerCollector(ctx).run())
    finally:
        os.unlink(ledger_path)
        os.environ.pop("EPHEMERIS_LEDGER_SOURCE", None)

    # GCP: the inventory as the asset API would list it; no billing export.
    for service, resource in (("run", "lumen-api"), ("run", "lumen-sync-worker"),
                              ("firestore", "(default)"), ("storage", "lumen-notes-attachments"),
                              ("storage", "lumen-notes-backups"), ("pubsub", "note-changes"),
                              ("pubsub", "note-changes-sub"), ("secretmanager", "lumen-api-config")):
        result.components.append(Component(
            provider="gcp", service=service, resource_id=resource, account="lumen-notes-prod",
            region="europe-west1", project="lumen-notes", tags={"assetType": service}))
    gcp = CollectorResult()
    GCPCollector(ctx)._collect_costs(gcp)
    add(gcp)

    # Resources in an account no registry file names: nothing can attribute them.
    if side_quest_active(day):
        for kind, rid in (("ec2", "instance/i-0sidequest"), ("ec2", "volume/vol-0sidequest")):
            result.components.append(Component(
                provider="aws", service=kind, resource_id=rid, account=SIDE_QUEST_ACCOUNT,
                region="us-west-2", project=None))

    ctx["components"] = result.components

    # GitHub, uptime, inbox and security: real code, faked I/O.
    github._gh = security._gh = fake_github(day)
    github._days_since = lambda iso: (day - datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").date()).days
    add(github.GitHubCollector(ctx).run())

    uptime._cert_days = lambda host: float((CERT_EXPIRES - day).days)
    up = CollectorResult()
    for p in projects:
        if p.name == "northwind-shop":
            uptime.UptimeCollector(ctx)._cert(p.name, p["monitor"]["urls"][0], cfg.get("uptime", {}), up)
    add(up)

    inbox.INBOX_DIR = os.path.join(EXAMPLES, "inbox")
    inbox._days_until = lambda deadline: (deadline - day).days
    add(inbox.InboxCollector(ctx).run())

    sec = security.SecurityCollector(ctx)
    sec.ignore, sec.accepted, sec.accepted_count, sec.today = set(), [], {}, day
    sec.tools = {"osv-scanner": "osv-scanner"}
    security._run = fake_osv
    atlas = next(p for p in projects if p.name == "atlas-ingest")
    sec_result = CollectorResult()
    sec._scan(sec_result, empty_dir, "atlas-ingest", atlas, atlas.repo)
    security.REVIEWS_DIR = REVIEWS if day >= date(2026, 11, 15) else empty_dir
    security.SITE_SCANS_DIR = SCANS
    sec._reviews(sec_result, cfg.get("security", {}))
    sec._site_scans(sec_result, cfg.get("security", {}))
    add(sec_result)

    SimDate.current = day
    rules_engine.date = SimDate
    signals = sort_signals(result.signals + rules_engine.apply_rules(
        projects, result.components, result.costs, cfg))

    snap = build_snapshot(projects, result.components, signals, result.costs, result.errors)
    snap["date"] = day.isoformat()
    snap["generated_at"] = "{}T07:30:00+00:00".format(day.isoformat())
    return snap


def rounded(value):
    """Two decimals everywhere: binary float noise would otherwise print as long
    digit runs, which the public-copy check rightly refuses."""
    if isinstance(value, float):
        return round(value, 2)
    if isinstance(value, dict):
        return {k: rounded(v) for k, v in value.items()}
    if isinstance(value, list):
        return [rounded(v) for v in value]
    return value


def main() -> int:
    from core.rules import load_rules
    cfg = load_rules()
    os.environ.pop("EPHEMERIS_GCP_BILLING_TABLE", None)

    if os.path.isdir(OUT_DIR):
        shutil.rmtree(OUT_DIR)
    os.makedirs(OUT_DIR)

    empty_dir = tempfile.mkdtemp()
    try:
        for offset in range(DAYS - 1, -1, -1):
            day = END - timedelta(days=offset)
            snap = rounded(simulate(day, cfg, empty_dir))
            with open(os.path.join(OUT_DIR, day.isoformat() + ".json"), "w") as fh:
                json.dump(snap, fh, indent=2, sort_keys=True)
    finally:
        shutil.rmtree(empty_dir, ignore_errors=True)

    t = snap["totals"]
    print("{} snapshots in {} | last day: {} projects, {} components ({} orphans), "
          "{} signals".format(DAYS, os.path.relpath(OUT_DIR, ROOT), t["projects"],
                               t["components"], t["orphans"], t["signals"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
