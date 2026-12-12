"""Lambda entry point: pull org-wide cost data + per-project resource
inventory, render the dashboard, publish it to S3. Triggered daily by
EventBridge Scheduler.

Publishes two objects. index.html is the standalone daily dashboard.
data.json is the same figures unrendered, which the Ephemeris collector
reads: that keeps a single implementation of the role chain here, and means
Ephemeris itself never needs AWS credentials.
"""

import json
import os
from datetime import datetime, timezone

import boto3

from aws_clients import execution_session, spoke_session
from cost import get_cost_summary
from dns_records import get_dns
from org_accounts import get_org_accounts
from render import render_dashboard
from resources import get_resources

COST_LEDGER_EXECUTION_ROLE_ARN = os.environ["COST_LEDGER_EXECUTION_ROLE_ARN"]
ORG_COST_READONLY_ROLE_ARN = os.environ["ORG_COST_READONLY_ROLE_ARN"]
PROJECT_ACCOUNTS = json.loads(os.environ["PROJECT_ACCOUNTS"])  # {name: {"account_id": .., "region": ..}}
ACCOUNT_NAMES = json.loads(os.environ.get("ACCOUNT_NAMES", "{}"))  # {account_id: display_name}, all known accounts
SITE_BUCKET = os.environ["SITE_BUCKET"]
SITE_KEY = os.environ.get("SITE_KEY", "index.html")
DATA_KEY = os.environ.get("DATA_KEY", "data.json")


def lambda_handler(event, context):
    execution = execution_session(COST_LEDGER_EXECUTION_ROLE_ARN)

    known_account_ids = [info["account_id"] for info in PROJECT_ACCOUNTS.values()]
    cost_session = spoke_session(execution, ORG_COST_READONLY_ROLE_ARN, "cost-ledger-cost")
    cost_summary = get_cost_summary(cost_session, ACCOUNT_NAMES, known_account_ids)

    # Same rule as DNS below: unreadable must not look like "no accounts".
    try:
        org_accounts = get_org_accounts(cost_session)
    except Exception as exc:  # noqa: BLE001
        org_accounts = {"error": type(exc).__name__}

    resources_by_project = {}
    dns_by_project = {}
    for name, info in PROJECT_ACCOUNTS.items():
        role_arn = f"arn:aws:iam::{info['account_id']}:role/OrgAutomationReadOnly"
        session = spoke_session(execution, role_arn, f"cost-ledger-{name}")
        resources_by_project[name] = get_resources(session, info["region"])
        # An account whose DNS cannot be read must not take the dashboard down,
        # but must not look empty either: the error travels to the collector.
        try:
            dns_by_project[name] = get_dns(session)
        except Exception as exc:  # noqa: BLE001
            dns_by_project[name] = {"error": type(exc).__name__}

    html = render_dashboard(cost_summary, resources_by_project)

    s3 = boto3.client("s3")
    s3.put_object(
        Bucket=SITE_BUCKET,
        Key=SITE_KEY,
        Body=html.encode("utf-8"),
        ContentType="text/html; charset=utf-8",
        CacheControl="no-cache",
    )

    # The structured form of what the dashboard just rendered. Written
    # second so a rendering failure never leaves stale HTML paired with
    # fresh data.
    s3.put_object(
        Bucket=SITE_BUCKET,
        Key=DATA_KEY,
        Body=json.dumps({
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "accounts": ACCOUNT_NAMES,
            "cost": cost_summary,
            "resources": resources_by_project,
            "dns": dns_by_project,
            "org_accounts": org_accounts,
        }, default=str).encode("utf-8"),
        ContentType="application/json; charset=utf-8",
        CacheControl="no-cache",
    )

    return {
        "statusCode": 200,
        "body": f"Published to s3://{SITE_BUCKET}/{SITE_KEY} and /{DATA_KEY}",
    }
