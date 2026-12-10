import unittest
from datetime import date, datetime

from scripts.resolve_market_date import resolve_market_date


class MarketDateTests(unittest.TestCase):
    def test_delayed_native_recovery(self):
        for utc in (
            "2026-12-09T14:49Z", "2026-12-10T16:51Z",
            "2026-12-10T05:00Z",  # New York midnight
            "2026-12-11T01:09Z", "2026-07-09T00:09Z",
        ):
            with self.subTest(utc=utc):
                self.assertIsNone(resolve_market_date("schedule", "", datetime.fromisoformat(utc)))

    def test_evening_dispatch_and_recovery(self):
        for day, primary, recovery in (
            ("2026-12-10", "2026-12-11T01:10Z", "2026-12-11T02:15Z"),
            ("2026-07-08", "2026-07-09T00:10Z", "2026-07-09T02:15Z"),
        ):
            for event, target, utc in (
                ("workflow_dispatch", day, primary), ("schedule", "", primary),
                ("schedule", "", recovery),
            ):
                with self.subTest(event=event, utc=utc):
                    self.assertEqual(resolve_market_date(event, target, datetime.fromisoformat(utc)),
                                     date.fromisoformat(day))

    def test_manual_and_backfill_before_snapshot(self):
        now = datetime.fromisoformat("2027-01-01T05:00Z")
        for target, expected in (("", date(2027, 1, 1)), ("2026-12-30", date(2026, 12, 30))):
            self.assertEqual(resolve_market_date("workflow_dispatch", target, now), expected)
