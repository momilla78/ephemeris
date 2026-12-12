"""GCP collector. Strictly read-only.

  inventory Cloud Asset Inventory, one call per project, enumerates every
            asset type without needing a per-service integration.

  cost      GCP has no equivalent of Cost Explorer: real figures only come
            from the BigQuery billing export. If it is not configured the
            collector says so as a signal rather than silently reporting
            zero - a dashboard that quietly under-reports spend is worse
            than one that admits it cannot see.

Credentials: Application Default Credentials
(`gcloud auth application-default login`). No service-account key files.
"""

import os
from typing import List

from collectors.base import Collector, CollectorResult
from core.models import Component, CostPoint, Signal
from core.registry import attribute

def _short(exc: Exception, limit: int = 240) -> str:
    """First meaningful line of a Google API exception, capped.

    These carry their explanation in the first line and then several
    screens of protobuf error details. Keeping the head is what makes the
    difference between a message someone reads and one they scroll past.
    """
    first = str(exc).strip().splitlines()[0] if str(exc).strip() else repr(exc)
    return first[:limit] + ("..." if len(first) > limit else "")


# asset type looks like "compute.googleapis.com/Instance"
def _split_asset_type(asset_type: str):
    if "/" not in asset_type:
        return asset_type, asset_type
    api, kind = asset_type.split("/", 1)
    return api.replace(".googleapis.com", ""), kind


class GCPCollector(Collector):
    name = "gcp"

    def collect(self) -> CollectorResult:
        result = CollectorResult()
        # Archived projects are deliberately dead, so asking GCP about them
        # produces findings nobody will ever act on. The GitHub collector
        # already skipped them; this one did not, and went on reporting a
        # disabled Cloud Asset API on a project that had been torn down.
        gcp_projects = sorted({
            g for p in self.ctx["projects"]
            if p.get("status") != "archived"
            for g in p.gcp_projects
        })
        if not gcp_projects:
            return result

        self._collect_inventory(gcp_projects, result)
        self._collect_costs(result)
        return result

    def _collect_inventory(self, gcp_projects: List[str], result: CollectorResult):
        try:
            from google.cloud import asset_v1
        except ImportError:
            result.signals.append(Signal(
                kind="collector_unavailable", severity="medium", source=self.name,
                title="GCP libraries not installed",
                detail="google-cloud-asset cannot be imported, so the GCP "
                       "inventory was not read. No GCP resource appears in "
                       "this run: this is blindness, not a zero.",
                action="pip install -r requirements.txt in the project's venv",
            ))
            return

        try:
            client = asset_v1.AssetServiceClient()
        except Exception as exc:  # noqa: BLE001
            result.signals.append(Signal(
                kind="credentials_missing", severity="medium", source=self.name,
                title="GCP credentials not available",
                detail=_short(exc),
                action="gcloud auth application-default login",
            ))
            return

        index = self.ctx["index"]

        for gcp_project in gcp_projects:
            try:
                assets = client.list_assets(request={
                    "parent": "projects/{}".format(gcp_project),
                    "content_type": asset_v1.ContentType.RESOURCE,
                })
                for asset in assets:
                    api, kind = _split_asset_type(asset.asset_type)
                    result.components.append(Component(
                        provider="gcp",
                        service=api,
                        resource_id=asset.name.rsplit("/", 1)[-1],
                        account=gcp_project,
                        region=getattr(asset.resource, "location", "") or "",
                        project=attribute(index, "gcp", gcp_project),
                        tags={"assetType": kind},
                    ))
            except Exception as exc:  # noqa: BLE001
                result.signals.append(self._inventory_failure(gcp_project, exc))

    def _inventory_failure(self, gcp_project: str, exc: Exception) -> Signal:
        """Turn an API failure into something with an action attached.

        Google raises these as protobuf error details - a screenful of
        nested metadata whose one useful sentence is buried in the middle.
        Dumped raw into the run output it reads as noise and gets skipped,
        which is the same outcome as not reporting it at all.
        """
        text = str(exc)
        disabled = ("has not been used in project" in text
                    or "SERVICE_DISABLED" in text)
        if disabled:
            return Signal(
                kind="api_disabled", severity="medium", source=self.name,
                project=self.ctx["index"].get("gcp_project", {}).get(gcp_project),
                title="Cloud Asset API not enabled",
                detail="The inventory of {} cannot be read while "
                       "cloudasset.googleapis.com stays disabled. Enabling it "
                       "is free; this collector's calls stay within the free "
                       "quota.".format(gcp_project),
                action="gcloud services enable cloudasset.googleapis.com "
                       "--project {}".format(gcp_project),
                url="https://console.cloud.google.com/apis/library/"
                    "cloudasset.googleapis.com?project={}".format(gcp_project),
            )
        return Signal(
            kind="collector_error", severity="medium", source=self.name,
            project=self.ctx["index"].get("gcp_project", {}).get(gcp_project),
            title="GCP inventory failed for {}".format(gcp_project),
            detail=_short(exc),
            action="Check permissions and API enablement on the project",
        )

    def _collect_costs(self, result: CollectorResult):
        table = os.getenv("EPHEMERIS_GCP_BILLING_TABLE", "").strip()
        if not table:
            result.signals.append(Signal(
                kind="cost_source_missing", severity="medium", source=self.name,
                title="GCP costs not visible",
                detail="EPHEMERIS_GCP_BILLING_TABLE not configured: without the "
                       "BigQuery billing export GCP costs cannot be read via API "
                       "and the total is understated.",
                action="Enable the BigQuery billing export and set "
                       "EPHEMERIS_GCP_BILLING_TABLE in .env",
                url="https://console.cloud.google.com/billing",
            ))
            return

        from google.cloud import bigquery

        client = bigquery.Client()
        # Two months, aggregated the same way as the AWS side so both
        # providers land in one comparable CostPoint stream.
        query = """
            SELECT
              FORMAT_DATE('%Y-%m', DATE(usage_start_time)) AS month,
              service.description AS service,
              project.id AS gcp_project,
              SUM(cost) AS amount
            FROM `{}`
            WHERE DATE(usage_start_time) >= DATE_SUB(
                DATE_TRUNC(CURRENT_DATE(), MONTH), INTERVAL 2 MONTH)
            GROUP BY month, service, gcp_project
            HAVING amount > 0
        """.format(table)

        index = self.ctx["index"]
        for row in client.query(query).result():
            result.costs.append(CostPoint(
                month=row["month"], provider="gcp", service=row["service"],
                project=attribute(index, "gcp", row["gcp_project"]),
                account=row["gcp_project"], amount=float(row["amount"]),
            ))
