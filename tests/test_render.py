"""lambda/render.py: strings from AWS never become markup or script in the page."""

import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lambda"))

from render import CHART_JS_CDN, CHART_JS_SRI, render_dashboard  # noqa: E402

SCRIPT = "</script><script>alert(1)</script>"
IMG = "<img src=x onerror=alert(1)>"


def page():
    summary = {
        "mtd_total": 3.0, "forecast_total": 4.0,
        "per_project": [{"project": "p<b>1</b>", "mtd_total": 3.0,
                         "services": [{"service": SCRIPT, "amount": 2.0},
                                      {"service": "Amazon S3", "amount": 1.0}]}],
    }
    resources = {"p<b>1</b>": [{"type": "s3'bucket", "arn": 'arn:aws:s3:::x"y',
                                "tags": {"Environment": IMG}}]}
    return render_dashboard(summary, resources)


class TestRender(unittest.TestCase):
    def test_aws_strings_are_escaped(self):
        html = page()
        self.assertNotIn(IMG, html)
        self.assertNotIn("<b>1</b>", html)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", html)
        self.assertIn("s3&#x27;bucket", html)
        self.assertIn("x&quot;y", html)

    def test_chart_data_cannot_close_the_script(self):
        html = page()
        self.assertNotIn(SCRIPT, html)
        # Exactly the two real script tags: the CDN one and the chart one.
        self.assertEqual(len(re.findall(r"<script\b", html)), 2)
        self.assertEqual(html.count("</script>"), 2)
        self.assertIn('"Amazon S3"', html)

    def test_chart_js_carries_its_integrity(self):
        html = page()
        self.assertIn('<script src="{}" integrity="{}" crossorigin="anonymous">'.format(
            CHART_JS_CDN, CHART_JS_SRI), html)
        self.assertTrue(CHART_JS_SRI.startswith("sha512-"))


if __name__ == "__main__":
    unittest.main()
