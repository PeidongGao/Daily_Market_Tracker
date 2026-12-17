import sys
import unittest
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import fetch_data as feed
from sync_mirror import mirror_date

DAY = date(2026, 12, 16)


def chart(days=(15, 16), opens=(99, 101), closes=(100, None), hours=(9, 9)):
    stamps = [datetime(2026, 12, d, h, tzinfo=feed.TIMEZONE).timestamp()
              for d, h in zip(days, hours, strict=True)]
    return {"chart": {"result": [{"timestamp": stamps, "indicators": {
        "quote": [{"open": list(opens), "close": list(closes)}]}}]}}


class RecoveryTests(unittest.TestCase):
    @patch("fetch_data.get_json")
    def test_fallback_before_accepting_http_success(self, get):
        for bad in (chart((14, 15)), chart((14, 16)), chart(opens=(99, None)),
                    chart(closes=(None, 102)), chart(closes=(0, 102)),
                    chart(opens=(99, float("nan"))), chart(opens=(100,)),
                    {"chart": {"error": "delayed"}}, {}):
            get.reset_mock()
            get.side_effect = [bad, chart()]
            bars = feed.fetch_daily_bars("^GSPC", target=DAY)
            self.assertEqual(feed.gap_fields(bars, DAY)["gap_pct"], 1)
            self.assertIn("query2.", get.call_args.args[0])

    @patch("fetch_data.get_json")
    def test_other_window_and_closed_failure(self, get):
        stale = chart((14, 15))
        get.side_effect = [stale, stale, chart()]
        feed.fetch_daily_bars("^GSPC", target=DAY)
        self.assertIn("range=1mo", get.call_args.args[0])
        get.side_effect = None
        get.return_value = chart((14, 15, 16), (99, 100, 101), (98, None, 102), (9, 9, 9))
        with self.assertRaisesRegex(feed.DataUnavailable, "2026-12-15 close"):
            feed.fetch_daily_bars("^GSPC", target=DAY)

    @patch("fetch_data.get_json")
    def test_evening_quote_cannot_replace_session(self, get):
        get.return_value = chart((15, 16, 16), (99, 101, 110), (100, 105, 111), (0, 0, 22))
        bars = feed.fetch_daily_bars("NQ=F", target=DAY)
        self.assertEqual(feed.gap_fields(bars, DAY)["open"], 101)
        get.return_value = chart(hours=(0, 22))
        with self.assertRaises(feed.DataUnavailable):
            feed.fetch_daily_bars("DX-Y.NYB", target=DAY)

    @patch("fetch_data.get_json")
    def test_bitcoin_utc_and_metadata_fallback(self, get):
        get.side_effect = [chart((14, 15)), chart(), {}, {"chart": {"result": [
            {"meta": {"regularMarketPrice": 102}}]}}]
        bars = feed.fetch_daily_bars("BTC-USD", UTC, require_close=False, target=DAY)
        self.assertEqual(bars, [{"date": DAY, "open": 101}])
        self.assertEqual(feed.fetch_current_price("BTC-USD"), 102)

    def test_late_mirror_avoids_future_session(self):
        for utc, expected in (("2026-12-16T13:39Z", "2026-12-15"),
                              ("2026-12-17T02:35Z", "2026-12-16"),
                              ("2026-07-06T12:00Z", "2026-07-02")):
            self.assertEqual(mirror_date("schedule", datetime.fromisoformat(utc)).isoformat(), expected)
        self.assertEqual(mirror_date("workflow_dispatch", datetime.fromisoformat("2026-12-16T13:39Z")), DAY)
