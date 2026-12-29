"""AWS data, by way of Cost Ledger.

Cost Ledger (lambda/, infra/ledger/) runs daily inside a dedicated
automation account, follows the cross-account role chain, and knows each
account's region. Re-implementing that here would mean two copies of the
same logic drifting apart, and would force this machine to hold AWS
credentials. So it publishes data.json and this reads it.

Consequence worth stating plainly: AWS figures are as fresh as the last
Lambda run, not as fresh as this one. The collector reports that age, and
complains when it gets stale - silently serving week-old costs as current
would be worse than saying nothing.

Source is either a URL (the CloudFront dashboard, whose access key lives in
.env) or a local file, for offline runs and tests.
"""

import json
import os
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from collectors.base import Collector, CollectorResult, redact
from core.models import Component, CostPoint, Signal
from core.registry import attribute

# Cost Ledger runs daily; twice that is late enough to mean something broke.
STALE_AFTER_HOURS = 48


def _load(source: str) -> Dict[str, Any]:
    if source.startswith(("http://", "https://")):
        with urllib.request.urlopen(source, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    with open(os.path.expanduser(source)) as fh:
        return json.load(fh)


def _age_hours(iso: Optional[str]) -> Optional[float]:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - dt).total_seconds() / 3600


def _host(name: str) -> str:
    """DNS names compare case-insensitively and Route 53 adds a trailing dot."""
    return name.rstrip(".").lower()


def _service_from_arn(arn: str) -> str:
    parts = arn.split(":", 5)
    return parts[2] if len(parts) >= 6 else "unknown"


def _name_from_arn(arn: str) -> str:
    parts = arn.split(":", 5)
    return parts[5] if len(parts) >= 6 else arn


def _region_from_arn(arn: str) -> str:
    parts = arn.split(":", 5)
    return parts[3] if len(parts) >= 6 else ""


class CostLedgerCollector(Collector):
    name = "cost_ledger"

    def collect(self) -> CollectorResult:
        result = CollectorResult()
        source = os.getenv("EPHEMERIS_LEDGER_SOURCE", "").strip()

        if not source:
            result.signals.append(Signal(
                kind="cost_source_missing", severity="medium", source=self.name,
                title="AWS data not configured",
                detail="EPHEMERIS_LEDGER_SOURCE not set: without Cost Ledger's "
                       "data.json, AWS costs and components are not visible.",
                action="Set EPHEMERIS_LEDGER_SOURCE in .env to the data.json URL "
                       "(access key included) or a local path",
            ))
            return result

        try:
            data = _load(source)
        except Exception as exc:  # noqa: BLE001
            result.signals.append(Signal(
                kind="collector_no_access", severity="high", source=self.name,
                title="Cost Ledger data.json unreachable",
                detail=redact("{}: {}".format(type(exc).__name__, exc)),
                action="Check that the daily Lambda is still publishing and "
                       "that the access key is valid",
            ))
            return result

        self._freshness(data, result)
        self._uninventoried(data, result)
        self._costs(data, result)
        self._components(data, result)
        self._dns(data, result)
        self._org_accounts(data, result)
        return result

    def _project_of(self, data: Dict, name: str) -> str:
        """The registry project behind a name the Cost Ledger grouped under.

        They differ only for a project's additional accounts, published as
        <project>-<label> (infra/ledger/registry.tf).
        """
        ids = {n: str(a) for a, n in (data.get("accounts") or {}).items()}
        return attribute(self.ctx["index"], "aws", ids.get(name, "")) or name

    # --- checks ------------------------------------------------------------

    def _freshness(self, data: Dict, result: CollectorResult):
        age = _age_hours(data.get("generated_at"))
        if age is None or age <= STALE_AFTER_HOURS:
            return
        result.signals.append(Signal(
            kind="stale_data", severity="high", source=self.name,
            title="AWS data is stale",
            detail="{:.0f} hours old. Cost Ledger should publish every day at 06:00 "
                   "UTC. The costs and components shown are from that date.".format(age),
            value=age,
            action="Check the logs of the cost-ledger Lambda in the "
                   "automation account",
        ))

    def _uninventoried(self, data: Dict, result: CollectorResult):
        """A registered account Cost Ledger does not scan is invisible, not empty.

        Cost Ledger reads the registry when infra/ledger is applied, not when
        it runs, so registering an account is not enough: a freshly registered
        account can sit there with its resources unseen, and nothing says so.
        Accounts marked `inventory: false` have no read-only role and are
        skipped on purpose.
        """
        if "accounts" not in data:
            return  # older data shape: nothing to compare against
        known = {str(a) for a in (data.get("accounts") or {})}

        for project in self.ctx["projects"]:
            for entry in project._raw_aws:
                if isinstance(entry, dict) and entry.get("inventory", True) is False:
                    continue
                account = str(entry["id"] if isinstance(entry, dict) else entry)
                if account in known:
                    continue
                # The id stays out of the title: titles reach Slack, account ids may not.
                result.signals.append(Signal(
                    kind="account_not_inventoried", severity="medium",
                    source=self.name, project=project.name,
                    title="AWS account registered but not inventoried by Cost Ledger",
                    detail="Account {} ({}) is in the registry but not in Cost "
                           "Ledger's data: its resources and costs are not "
                           "visible.".format(
                               account, project.aws_regions.get(account, "region ?")),
                    action="terraform apply in infra/ledger (automation SSO "
                           "session), then check the next data.json",
                ))

    def _costs(self, data: Dict, result: CollectorResult):
        cost = data.get("cost") or {}
        index = self.ctx["index"]

        # Amounts are USD, as Cost Explorer reports them: nothing converts.
        # The current month and the closed ones share the same shape.
        for period in [cost] + (cost.get("closed_months") or []):
            month = str(period.get("month_start", ""))[:7]
            for entry in period.get("per_project", []):
                account = str(entry.get("account_id", ""))
                project = attribute(index, "aws", account)
                for svc in entry.get("services", []):
                    result.costs.append(CostPoint(
                        month=month, provider="aws",
                        service=svc.get("service", "?"),
                        project=project, account=account,
                        amount=float(svc.get("amount", 0)),
                    ))

        # The forecast is the one figure a monthly snapshot cannot recompute,
        # so it is carried as a signal rather than dropped.
        forecast = cost.get("forecast_total")
        mtd = cost.get("mtd_total")
        if forecast and mtd is not None and forecast > mtd:
            result.signals.append(Signal(
                kind="cost_forecast", severity="info", source=self.name,
                title="Month-end forecast {:.2f} USD".format(forecast),
                detail="Spent so far {:.2f} USD since {}.".format(
                    mtd, cost.get("month_start", "?")),
                value=float(forecast),
            ))

    def _org_accounts(self, data: Dict, result: CollectorResult):
        """An account of the organisation that no registry file names.

        The registry is where everything starts, so an account missing from it
        is invisible to every other check: no cost attribution, no inventory,
        no kill switch written down. Accounts the registry knows but marks
        `inventory: false` (management, automation) count as registered.
        Suspended accounts are skipped: they are on their way out.
        """
        org = data.get("org_accounts")
        if org is None:
            return  # data.json older than this check
        if "error" in org:
            result.signals.append(Signal(
                kind="org_accounts_unreadable", severity="medium", source=self.name,
                title="AWS account list unreadable",
                detail="Organizations answered with {}: new accounts are not "
                       "checked until this is solved.".format(org["error"]),
                action="Check that the OrgCostReadOnly role has "
                       "organizations:ListAccounts",
            ))
            return

        registered = {str(a["id"] if isinstance(a, dict) else a)
                      for p in self.ctx["projects"] for a in p._raw_aws}
        for account_id, info in sorted(org.items()):
            if info.get("status") != "ACTIVE" or account_id in registered:
                continue
            # The id stays out of the title: titles reach Slack, account ids may not.
            result.signals.append(Signal(
                kind="aws_account_unregistered", severity="medium", source=self.name,
                title="Unregistered AWS account: {}".format(info.get("name", "?")),
                detail="Account {} belongs to the organization but no file in "
                       "registry/ lists it under cloud.aws_accounts: its costs "
                       "and resources stay without a project.".format(account_id),
                action="Add it to cloud.aws_accounts of the right project in "
                       "registry/ (with its region), then terraform apply in infra/ledger",
            ))

    def _dns(self, data: Dict, result: CollectorResult):
        """NS delegations that point at a zone that no longer exists.

        A delegation (an NS record that is not the zone's own apex) is live
        only if some account owns a public zone with that name and that name
        server set; otherwise whoever creates a zone there can answer for the
        subdomain. Aliases to CloudFront are deliberately not judged: Amplify
        owns its distributions, so no account lists them and a live site
        hosted there would be reported as dangling every day.

        Limit: only the accounts Cost Ledger inventories are seen. A
        delegation to a zone living in the management or automation account
        would be reported as dangling. If any account could not be read the
        judgement is skipped entirely, since a missing zone may simply be there.
        """
        dns = data.get("dns")
        if dns is None:
            return  # data.json older than the DNS check: nothing to compare

        unreadable = sorted(name for name, d in dns.items() if "error" in d)
        for name in unreadable:
            result.signals.append(Signal(
                kind="dns_unreadable", severity="medium", source=self.name,
                project=self._project_of(data, name),
                title="DNS unreadable by Cost Ledger",
                detail="Route 53 or CloudFront answered with {}: orphaned "
                       "records are not checked until this is solved.".format(
                           dns[name]["error"]),
                action="Check the permissions of the OrgAutomationReadOnly role "
                       "in the account and the logs of the cost-ledger Lambda",
            ))
        if unreadable:
            return

        zone_ns = {}      # zone name -> set of apex name servers
        for entry in dns.values():
            for zone in entry["zones"]:
                apex = _host(zone["name"])
                zone_ns[apex] = {_host(v) for rec in zone["records"]
                                 if _host(rec["name"]) == apex for v in rec["values"]}

        for owner, entry in dns.items():
            for zone in entry["zones"]:
                apex = _host(zone["name"])
                for rec in zone["records"]:
                    name = _host(rec["name"])
                    if name == apex:
                        continue
                    if zone_ns.get(name) == {_host(v) for v in rec["values"]}:
                        continue
                    result.signals.append(Signal(
                        kind="dns_dangling", severity="high", source=self.name,
                        project=self._project_of(data, owner),
                        title="Dangling DNS delegation: {}".format(name),
                        detail="{} is delegated to the name servers of a zone "
                               "that no longer exists (parent zone {}).".format(name, apex),
                        action="Remove the NS record from zone {} if the project "
                               "is closed; if it is not, recreate the zone".format(apex),
                    ))

    def _components(self, data: Dict, result: CollectorResult):
        """Attribution comes from the grouping, not from the ARN.

        Cost Ledger assumed one account's role to fetch each list, so the
        key it grouped under is authoritative. The ARN is not: S3 and a few
        other global services leave the account field empty
        (arn:aws:s3:::bucket), which sent those resources down the tag
        fallback and split one project into two - `Shop_App` from the registry
        beside a phantom `shopapp` from the Project tag.
        """
        by_name = {p["name"]: p for p in self.ctx["projects"]}

        ids = {n: str(a) for a, n in (data.get("accounts") or {}).items()}

        for name, resources in (data.get("resources") or {}).items():
            project_name = self._project_of(data, name)
            project = by_name.get(project_name)
            # Fill in the account the ARN may be missing, so per-account
            # views stay complete.
            fallback_account = ids.get(name) or (project.aws_accounts[0] if (
                project and project.aws_accounts) else "")

            for res in resources:
                arn = res.get("arn", "")
                account = arn.split(":")[4] if arn.count(":") >= 5 else ""
                result.components.append(Component(
                    provider="aws",
                    service=_service_from_arn(arn),
                    resource_id=_name_from_arn(arn),
                    account=account or fallback_account,
                    region=_region_from_arn(arn),
                    tags=res.get("tags", {}) or {},
                    project=project_name,
                ))
