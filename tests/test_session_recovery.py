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
        for iso in ("2026-12-22T08:44", "2026-12-22T17:00", "2026-12-25T12:00",
                    "2026-12-19T12:00"):
            self.assertIsNone(capture_opens.capture(datetime.fromisoformat(iso).replace(tzinfo=feed.TIMEZONE)))
        def good(url):
            symbol = urlsplit(url).path.split("/")[-1]
            return chart(symbol, "1d", [stamp("2026-12-21"), stamp("2026-12-22")],
                         [106.43, 106.182], [106.16, 106.1])

        with patch.object(feed, "get_json", side_effect=good) as get:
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

    def test_accumulate_partial_reads_then_collect_only_bitcoin(self):
        requested = []
        missing = {"GC=F", "^DJI"}

        def quotes(symbol, *, target, recover):
            self.assertTrue(recover)
            requested.append(symbol)
            if symbol in missing:
                raise feed.DataUnavailable("delayed")
            return [{"date": feed.previous_session(target), "close": 100.0},
                    {"date": target, "open": 101.0}]

        def stage(t):
            requested.clear()
            now = datetime.fromisoformat("2026-12-22T" + t).replace(tzinfo=feed.TIMEZONE)
            data = capture_opens.capture(now, self.path)
            self.path.write_text(json.dumps(data))
            return data["bars"]

        with patch.object(capture_opens, "fetch_daily_bars", side_effect=quotes):
            first = stage("08:45")
            self.assertEqual(set(requested), {"NQ=F", "^VIX", "GC=F", "^TNX", DXY, "CL=F"})
            self.assertEqual(len(first), 5)
            missing.remove("GC=F")
            second = stage("09:45")
            self.assertEqual(set(requested), {"^GSPC", "^DJI", "GC=F"})
            self.assertEqual(len(second), 7)
            self.assertEqual(stage("11:45"), second)
            self.assertEqual(requested, ["^DJI"])
            missing.clear()
            last = stage("16:15")
            self.assertEqual(requested, ["^DJI"])
            self.assertEqual(len(last), 8)
            self.assertEqual(last[DXY], first[DXY])
            self.assertEqual(last["^GSPC"], second["^GSPC"])
            self.assertEqual(stage("16:35"), last)
            self.assertEqual(requested, [])

        with patch.object(feed, "fetch_daily_bars") as daily, patch.object(
                feed, "fetch_current_price", return_value=98.0) as current:
            daily.side_effect = lambda *a, target, **kw: [{"date": target, "open": 100.0}]
            row = feed.fetch_record(DAY)
            self.assertEqual(daily.call_count, 1)
            self.assertEqual(daily.call_args.args[0], "BTC-USD")
            current.assert_called_once_with("BTC-USD")
            self.assertEqual(row["bitcoin_change_pct"], "-2.000000")
            for key, _, _ in feed.INSTRUMENTS:
                if key != "bitcoin":
                    self.assertEqual(row[key + "_gap_pct"], "1.000000")

    def test_ny_clock_and_invalid_cached_items(self):
        for day, hour in (("2026-07-08", 12), ("2026-12-22", 13)):
            now = datetime.fromisoformat(f"{day}T{hour}:45Z")
            target = date.fromisoformat(day)
            with patch.object(capture_opens, "fetch_daily_bars", return_value=[
                    {"date": feed.previous_session(target), "close": 10},
                    {"date": target, "open": 11}]) as get:
                data = capture_opens.capture(now)
                self.assertEqual(get.call_count, 6)
                data["bars"]["^GSPC"] = dict(data["bars"][DXY])  # too early
                data["bars"]["^VIX"]["open"] = -1
                data["bars"]["GC=F"]["captured_at"] = "2026-06-01T12:00Z"
                self.path.write_text(json.dumps(data))
                restored = feed.saved_openings(self.path, target)
                self.assertEqual(set(restored), {"NQ=F", "^TNX", DXY, "CL=F"})
                self.assertEqual(feed.saved_openings(self.path, feed.previous_session(target)), {})

    def test_equity_early_close_and_futures_holiday_bar(self):
        # Dec 24 is a short session, Dec 25 closed, Dec 28 the next regular open.
        monday = date(2026, 12, 28)
        self.assertTrue(feed.valid_previous_date("^GSPC", date(2026, 12, 24), monday))
        self.assertFalse(feed.valid_previous_date("^DJI", date(2026, 12, 25), monday))
        # A futures contract can supply a Monday bar on a cash-market holiday.
        tuesday = date(2026, 9, 8)
        labor_day = date(2026, 9, 7)
        self.assertTrue(feed.valid_previous_date("NQ=F", labor_day, tuesday))
        self.assertFalse(feed.valid_previous_date("^GSPC", labor_day, tuesday))
        self.assertFalse(feed.valid_previous_date("NQ=F", date(2026, 9, 6), tuesday))
        self.assertFalse(feed.valid_previous_date("NQ=F", date(2026, 9, 3), tuesday))

    def test_wrong_instrument_cannot_seed_cache(self):
        with patch.object(feed, "get_json", return_value=bad_daily(DXY)):
            with self.assertRaisesRegex(feed.DataUnavailable, "unexpected daily instrument"):
                feed.fetch_daily_bars("NQ=F", target=DAY)

    def test_sunday_night_is_not_a_weekday(self):
        with patch.object(feed, "get_json") as get:
            with self.assertRaises(feed.DataUnavailable):
                feed._intraday_open(DXY, date(2026, 12, 21))
            get.assert_not_called()
