"""The month arithmetic and the shape of closed months in the Lambda."""

import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lambda"))

from cost import _closed_months, _closed_months_start  # noqa: E402


class FakeCostExplorer:
    def get_cost_and_usage(self, **kwargs):
        self.period = kwargs["TimePeriod"]
        group = lambda service, amount: {
            "Keys": ["111", service], "Metrics": {"UnblendedCost": {"Amount": amount}}}
        return {"ResultsByTime": [{"TimePeriod": {"Start": "2026-11-01"},
                                   "Groups": [group("S3", "2.5"), group("Tax", "0")]}]}


class TestClosedMonths(unittest.TestCase):
    def test_start_crosses_the_year(self):
        self.assertEqual(_closed_months_start(date(2027, 1, 31)), "2026-11-01")

    def test_period_stops_before_the_current_month_and_drops_zeros(self):
        ce = FakeCostExplorer()
        months = _closed_months(ce, date(2026, 12, 15))
        self.assertEqual(ce.period, {"Start": "2026-10-01", "End": "2026-12-01"})
        self.assertEqual(months, [{"month_start": "2026-11-01", "per_project": [
            {"account_id": "111", "services": [{"service": "S3", "amount": 2.5}]}]}])
