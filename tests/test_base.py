"""collectors/base.py: one broken collector never aborts the run nor leaks a URL."""

import unittest

from collectors.base import Collector, CollectorResult


class Boom(Collector):
    name = "boom"

    def collect(self):
        raise ValueError("GET https://ledger.example.com/data.json?key=s3cr3t failed")


class Soft(Collector):
    name = "soft"

    def collect(self):
        return CollectorResult(errors=["http://hooks.example.com/services/T/B/x: 403"])


class TestCollectorErrors(unittest.TestCase):
    def test_exception_becomes_a_redacted_error(self):
        (error,) = Boom({}).run().errors
        self.assertTrue(error.startswith("boom: ValueError: GET <redacted url>"))
        self.assertNotIn("s3cr3t", error)
        self.assertNotIn("example.com", error)

    def test_errors_returned_by_collect_are_redacted_too(self):
        (error,) = Soft({}).run().errors
        self.assertEqual(error, "<redacted url> 403")


if __name__ == "__main__":
    unittest.main()
