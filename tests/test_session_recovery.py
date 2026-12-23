"""Exercise the real daily parser and recovery chain, including rollover."""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import capture_opens
import fetch_data as feed

DAY = date(2026, 12, 22)
DXY = "DX-Y.NYB"


def stamp(dt):
    return int(datetime.fromisoformat(dt).replace(tzinfo=feed.TIMEZONE).timestamp())


def chart(symbol, interval, timestamps, opens, closes):
    return {"chart": {"result": [{
        "meta": {"symbol": symbol, "dataGranularity": interval},
        "timestamp": timestamps,
        "indicators": {"quote": [{"open": opens, "close": closes}]}
    }]}}


def bad_daily(symbol, previous=106.16):
    return chart(symbol, "1d", [stamp("2026-12-21"), stamp("2026-12-22"),
                                 stamp("2026-12-22T20:02")],
                 [106.43, 106.129, 106.129], [previous, None, 106.148])


def feed_with_minutes(symbol, start, price, other_price=None, shift=0):
    def get(url):
        interval = parse_qs(urlsplit(url).query)["interval"][0]
        if interval == "1d":
            return bad_daily(symbol)
        value = other_price if interval == "5m" and other_price is not None else price
        return chart(symbol, interval, [stamp(start) + shift], [value], [value])
    return get


class SessionRecoveryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "opens.json"
        env = patch.dict(os.environ, SESSION_OPEN_FILE=str(self.path))
        env.start()
        self.addCleanup(env.stop)

    def test_correct_open_despite_all_daily_responses_duplicating_evening(self):
        for symbol, start, price in [(DXY, "2026-12-21T19:45", 106.182),
                                     ("NQ=F", "2026-12-21T18:00", 28165.50)]:
            with self.subTest(symbol=symbol), patch.object(
                    feed, "get_json", side_effect=feed_with_minutes(symbol, start, price)):
                bars = feed.fetch_daily_bars(symbol, target=DAY, recover=True)
                self.assertEqual(bars[1], {"date": DAY, "open": price})
                self.assertEqual(bars[0]["close"], 106.16)

    def test_cash_index_with_null_open_uses_exact_regular_open(self):
        def get(url):
            if "interval=1d" in url:
                return chart("^GSPC", "1d", [stamp("2026-12-21T09:30"), stamp("2026-12-22T09:30")],
                             [7345.25, None], [7349.16, None])
            return feed_with_minutes("^GSPC", "2026-12-22T09:30", 7313.68)(url)
        with patch.object(feed, "get_json", side_effect=get):
            bars = feed.fetch_daily_bars("^GSPC", target=DAY, recover=True)
        self.assertEqual(feed.gap_fields(bars, DAY)["open"], 7313.68)

    def test_no_nearest_or_disagreeing_or_invalid_minute(self):
        for kwargs in ({"shift": 60}, {"shift": 86400}, {"other_price": 105}, {"other_price": 0}):
            get = feed_with_minutes(DXY, "2026-12-21T19:45", 106.182, **kwargs)
            with self.subTest(kwargs=kwargs), patch.object(feed, "get_json", side_effect=get):
                with self.assertRaises(feed.DataUnavailable):
                    feed.fetch_daily_bars(DXY, target=DAY, recover=True)

    def test_do_not_guess_prior_close(self):
        with patch.object(feed, "get_json", return_value=bad_daily(DXY, None)) as get:
            with self.assertRaises(feed.DataUnavailable):
                feed.fetch_daily_bars(DXY, target=DAY, recover=True)
            self.assertTrue(all("interval=1d" in c.args[0] for c in get.call_args_list))

    def test_snapshot_only_in_daytime_and_no_bitcoin(self):
        for iso in ("2026-12-22T09:34", "2026-12-22T17:00", "2026-12-25T12:00",
                    "2026-12-19T12:00"):
            self.assertIsNone(capture_opens.capture(datetime.fromisoformat(iso).replace(tzinfo=feed.TIMEZONE)))
        good = chart(DXY, "1d", [stamp("2026-12-21"), stamp("2026-12-22")],
                     [106.43, 106.182], [106.16, 106.1])
        with patch.object(feed, "get_json", return_value=good) as get:
            saved = capture_opens.capture(datetime.fromisoformat("2026-12-22T16:15Z"))
            self.assertEqual(len(saved["bars"]), 8)
            self.assertFalse(any("BTC-USD" in c.args[0] for c in get.call_args_list))
        self.path.write_text(json.dumps(saved))
        with patch.object(feed, "get_json", return_value=bad_daily(DXY)) as get:
            bars = feed.fetch_daily_bars(DXY, target=DAY, recover=True)
            self.assertEqual(bars[1]["open"], 106.182)
            self.assertTrue(all("interval=1d" in c.args[0] for c in get.call_args_list))
        with patch.object(feed, "get_json", return_value=bad_daily(DXY, 105.55)):
            with self.assertRaisesRegex(feed.DataUnavailable, "conflicting prior close"):
                feed.fetch_daily_bars(DXY, target=DAY, recover=True)
        for change in ({"date": "2026-12-21"}, {"captured_at": "2026-12-22T23:00Z"},
                       {"captured_at": "2026-12-21T17:00Z"}, {"bars": {}}):
            self.path.write_text(json.dumps({**saved, **change}))
            self.assertIsNone(feed._saved_pair(DXY, DAY))
        self.path.write_text("unreadable")
        self.assertIsNone(feed._saved_pair(DXY, DAY))

    def test_sunday_night_is_not_a_weekday(self):
        with patch.object(feed, "get_json") as get:
            with self.assertRaises(feed.DataUnavailable):
                feed._intraday_open(DXY, date(2026, 12, 21))
            get.assert_not_called()
