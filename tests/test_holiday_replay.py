"""Recovery across Christmas 2026, including failed evening and delayed native runs."""
import json
import os
import sys
import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import daily_pipeline as pipeline
import evening_quote as btc
import fetch_data as feed
from scripts.resolve_market_date import resolve_market_date

DAY = date(2026, 12, 28)
EVENING = datetime.fromisoformat("2026-12-29T01:12:58Z")
NEXT = datetime.fromisoformat("2026-12-29T09:30:17Z")


def response(symbol, days=(24, 25, 27, 28)):
    times = [datetime(2026, 12, d, 3, tzinfo=feed.TIMEZONE).timestamp() for d in days]
    quote = {"open": [15.68, None, None, 17.14], "close": [14.82, None, None, 15.43],
             "high": [15.69, None, None, 17.29], "low": [14.69, None, None, 15.42],
             "volume": [0, None, 0, 0]}
    return {"chart": {"result": [{"meta": {"symbol": symbol}, "timestamp": times,
                                  "indicators": {"quote": [quote]}}]}}


class HolidayQuotes(unittest.TestCase):
    def test_empty_closed_days_only(self):
        for key, _, symbol in feed.INSTRUMENTS:
            if key != "bitcoin":
                with self.subTest(symbol=symbol), patch.object(feed, "get_json", return_value=response(symbol)):
                    bars = feed.fetch_daily_bars(symbol, target=DAY)
                    self.assertEqual(bars[0], {"date": date(2026, 12, 24), "close": 14.82})
                    self.assertEqual(bars[1]["open"], 17.14)

    def test_partial_holiday_and_missing_regular_session_fail(self):
        for field in ("high", "low", "open", "close", "volume"):
            for symbol in ("^VIX", "NQ=F"):
                data = response(symbol)
                data["chart"]["result"][0]["indicators"]["quote"][0][field][1] = 1
                with patch.object(feed, "get_json", return_value=data), self.assertRaises(feed.DataUnavailable):
                    feed.fetch_daily_bars(symbol, target=DAY)
        for days in [(23, 24, 25, 28), (23, 25, 27, 28), (24, 24, 25, 28)]:
            with patch.object(feed, "get_json", return_value=response("^VIX", days)):
                with self.assertRaises(feed.DataUnavailable):
                    feed.fetch_daily_bars("^VIX", target=DAY)

    def test_real_futures_session_is_kept(self):
        data = response("NQ=F")
        q = data["chart"]["result"][0]["indicators"]["quote"][0]
        q["open"][1], q["close"][1] = 15, 16
        with patch.object(feed, "get_json", return_value=data):
            self.assertEqual(feed.fetch_daily_bars("NQ=F", target=DAY)[0],
                             {"date": date(2026, 12, 25), "close": 16})


class Replay(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "evening.json"
        self.quote = {"symbol": "BTC-USD", "date": str(DAY), "quoted_at": "2026-12-29T01:12:53Z",
                      "sampled_at": EVENING.isoformat(), "open_date": "2026-12-29",
                      "current": 49144.85, "open": 48965.51171875}

    def test_first_price_survives_missing_utc_open_and_next_morning(self):
        class Clock(datetime):
            @classmethod
            def now(cls, tz):
                return EVENING.astimezone(tz)
        meta = dict(symbol="BTC-USD", regularMarketTime=int(EVENING.timestamp()) - 5,
                    regularMarketPrice=49144.85)
        with patch.object(btc, "datetime", Clock), patch.object(feed, "get_json", return_value={
                "chart": {"result": [{"meta": meta}]}}), patch.object(
                btc, "fetch_daily_bars", side_effect=feed.DataUnavailable("late open")):
            self.assertTrue(btc.prepare(self.file, DAY, EVENING))
        with patch.object(feed, "get_json") as get, patch.object(btc, "fetch_daily_bars",
                return_value=[{"date": NEXT.date(), "open": self.quote["open"]}]) as bars:
            self.assertFalse(btc.prepare(self.file, DAY, NEXT))
            self.assertAlmostEqual(btc.restore(self.file, DAY, NEXT)["change_pct"], .366254, places=6)
            bars.assert_called_once_with("BTC-USD", UTC, require_close=False, target=NEXT.date())
            get.assert_not_called()

    def test_reject_wrong_session_stale_future_or_missing_quote(self):
        for changes in ({"date": "2026-12-29"}, {"symbol": "^VIX"}, {"open_date": "2026-12-28"},
                        {"sampled_at": "2026-12-29T01:09:58Z"}, {"quoted_at": "2026-12-29T01:00:00Z"},
                        {"quoted_at": "2026-12-29T01:15:00Z"}, {"current": 0}, {"open": -1}):
            with self.subTest(changes=changes), self.assertRaises(feed.DataUnavailable):
                btc.validate({**self.quote, **changes}, DAY, NEXT)
        with patch.object(feed, "get_json") as get, self.assertRaises(feed.DataUnavailable):
            btc.prepare(self.file, DAY, NEXT)
        get.assert_not_called()

    def test_native_delayed_recovery_uses_saved_btc_for_yesterday(self):
        self.assertEqual(resolve_market_date("schedule", "", NEXT, replay=True), DAY)
        self.assertIsNone(resolve_market_date("schedule", "", NEXT - timedelta(days=1), replay=True))
        self.file.write_text(json.dumps(self.quote))
        with (patch.dict(os.environ, EVENING_QUOTE_FILE=str(self.file)),
              patch.object(pipeline, "datetime") as clock, patch.object(pipeline, "read_history", return_value=[]),
              patch.object(pipeline, "fetch_record", return_value={}) as fetch,
              patch.object(pipeline, "append_record"), patch.object(pipeline, "generate"),
              patch.object(pipeline, "export_svg")):
            clock.now.return_value = NEXT.astimezone(feed.TIMEZONE)
            self.assertEqual(pipeline.main(DAY, True), 0)
            fetch.assert_called_once_with(DAY, bitcoin=btc.restore(self.file, DAY, NEXT))
            clock.now.return_value += timedelta(days=1)
            self.assertEqual(pipeline.main(DAY, True), 1)
            self.assertEqual(fetch.call_count, 1)
