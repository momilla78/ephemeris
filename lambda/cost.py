"""Org-wide cost/forecast data via Cost Explorer, called through OrgCostReadOnly
(management account). Per-resource cost isn't available here — Cost Explorer
only breaks costs down to service level without a Cost and Usage Report (CUR)
with resource IDs enabled, which is a separate, heavier setup. Per-project
view therefore shows cost-per-AWS-service, and the full resource list (incl.
free resources) is a separate, unpriced section from resources.py.
"""

import calendar
from datetime import date, timedelta


def _month_bounds(today: date) -> tuple[str, str, str]:
    start = today.replace(day=1)
    last_day = calendar.monthrange(today.year, today.month)[1]
    end_exclusive = today.replace(day=last_day) + timedelta(days=1)
    tomorrow = today + timedelta(days=1)
    return start.isoformat(), tomorrow.isoformat(), end_exclusive.isoformat()


def _closed_months_start(today: date, months: int = 2) -> str:
    """First day of the month `months` before the current one."""
    start = today.replace(day=1)
    for _ in range(months):
        start = (start - timedelta(days=1)).replace(day=1)
    return start.isoformat()


def _closed_months(ce, today: date) -> list[dict]:
    """The two months before this one, per account and service.

    Charges can land after the last run of a month (a yearly domain renewal
    can), so a month is only right when it is read again afterwards.
    Two months, not one, so they can be compared with each other.
    """
    response = ce.get_cost_and_usage(
        TimePeriod={"Start": _closed_months_start(today), "End": today.replace(day=1).isoformat()},
        Granularity="MONTHLY",
        Metrics=["UnblendedCost"],
        GroupBy=[{"Type": "DIMENSION", "Key": "LINKED_ACCOUNT"}, {"Type": "DIMENSION", "Key": "SERVICE"}],
    )
    months = []
    for period in response["ResultsByTime"]:
        accounts: dict[str, list[dict]] = {}
        for group in period["Groups"]:
            account_id, service = group["Keys"]
            amount = float(group["Metrics"]["UnblendedCost"]["Amount"])
            if amount > 0:
                accounts.setdefault(account_id, []).append({"service": service, "amount": amount})
        months.append({
            "month_start": period["TimePeriod"]["Start"],
            "per_project": [{"account_id": a, "services": s} for a, s in accounts.items()],
        })
    return months


def get_cost_summary(session, account_name_by_id: dict[str, str], known_account_ids: list[str]) -> dict:
    ce = session.client("ce", region_name="us-east-1")
    today = date.today()
    month_start, tomorrow, month_end_exclusive = _month_bounds(today)

    mtd_by_account = ce.get_cost_and_usage(
        TimePeriod={"Start": month_start, "End": tomorrow},
        Granularity="MONTHLY",
        Metrics=["UnblendedCost"],
        GroupBy=[{"Type": "DIMENSION", "Key": "LINKED_ACCOUNT"}],
    )
    mtd_by_account_service = ce.get_cost_and_usage(
        TimePeriod={"Start": month_start, "End": tomorrow},
        Granularity="MONTHLY",
        Metrics=["UnblendedCost"],
        GroupBy=[{"Type": "DIMENSION", "Key": "LINKED_ACCOUNT"}, {"Type": "DIMENSION", "Key": "SERVICE"}],
    )

    mtd_total = 0.0
    # Cost Explorer only returns a group for accounts that had *any* cost
    # this month — an account with zero spend (e.g. a DNS-only
    # account) is simply absent from the response, not present with a
    # zero. Seed every known project account at 0 first so it still shows
    # up (with its resource inventory) even with nothing to bill.
    per_account_total: dict[str, float] = {account_id: 0.0 for account_id in known_account_ids}
    for group in mtd_by_account["ResultsByTime"][0]["Groups"]:
        account_id = group["Keys"][0]
        amount = float(group["Metrics"]["UnblendedCost"]["Amount"])
        per_account_total[account_id] = amount
        mtd_total += amount

    per_account_services: dict[str, list[dict]] = {}
    for group in mtd_by_account_service["ResultsByTime"][0]["Groups"]:
        account_id, service = group["Keys"]
        amount = float(group["Metrics"]["UnblendedCost"]["Amount"])
        if amount <= 0:
            continue
        per_account_services.setdefault(account_id, []).append({"service": service, "amount": amount})
    for services in per_account_services.values():
        services.sort(key=lambda s: s["amount"], reverse=True)

    forecast_rest_of_month = 0.0
    if tomorrow < month_end_exclusive:
        forecast = ce.get_cost_forecast(
            TimePeriod={"Start": tomorrow, "End": month_end_exclusive},
            Metric="UNBLENDED_COST",
            Granularity="MONTHLY",
        )
        forecast_rest_of_month = float(forecast["Total"]["Amount"])

    return {
        "month_start": month_start,
        "mtd_total": mtd_total,
        "forecast_total": mtd_total + forecast_rest_of_month,
        "closed_months": _closed_months(ce, today),
        "per_project": [
            {
                "account_id": account_id,
                "project": account_name_by_id.get(account_id, account_id),
                "mtd_total": total,
                "services": per_account_services.get(account_id, []),
            }
            for account_id, total in sorted(per_account_total.items(), key=lambda kv: kv[1], reverse=True)
        ],
    }
