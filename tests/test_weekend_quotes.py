"""Regression coverage for the Dec 21 Yahoo evening response."""
import sys
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import fetch_data as feed

MONDAY = date(2026, 12, 21)
DXY = "DX-Y.NYB"


def response(*rows):
    stamps = [datetime(2026, 12, day, hour, tzinfo=feed.TIMEZONE).timestamp()
              for day, hour, *_ in rows]
    quote = {key: list(column) for key, column in
             zip(("open", "close", "high", "low", "volume"), list(zip(*rows))[2:])}
    return {"chart": {"result": [{"timestamp": stamps, "indicators": {"quote": [quote]}}]}}


FRIDAY = (18, 0, 106.05, 106.29, 106.47, 105.81, 0)
SUNDAY = (20, 0, None, None, None, None, None)
DAILY = (21, 0, 106.43, 106.16, 106.43, 106.05, 0)
EVENING = (21, 20, 106.182, 106.188, 106.189, 106.139, 0)


@patch("fetch_data.get_json")
class WeekendQuotes(unittest.TestCase):
    def test_empty_weekend_only(self, get):
        for weekend in [(SUNDAY,), ((19, *SUNDAY[1:]), SUNDAY)]:
            get.return_value = response(FRIDAY, *weekend, DAILY, EVENING)
            bars = feed.fetch_daily_bars(DXY, target=MONDAY)
            self.assertEqual(bars, [{"date": date(2026, 12, 18), "close": 106.29},
                                    {"date": MONDAY, "open": 106.43}])

    def test_never_skip_missing_friday_or_partial_quote(self, get):
        for rows in [(SUNDAY, DAILY), ((17, *FRIDAY[1:]), SUNDAY, DAILY),
                     ((18, 0, 106, None), SUNDAY, DAILY),
                     (FRIDAY, (20, 0, 106, None), DAILY),
                     (FRIDAY, (20, 0, None, None, 106, None, None), DAILY),
                     (FRIDAY, SUNDAY, (21, 0, None, 106))]:
            with self.subTest(rows=rows), self.assertRaises(feed.DataUnavailable):
                get.return_value = response(*rows)
                feed.fetch_daily_bars(DXY, target=MONDAY)

    def test_christmas_weekend_with_no_friday_session(self, get):
        get.return_value = response((24, *FRIDAY[1:]), (27, 0, None, None, None, None, 0),
                                    (28, *DAILY[1:]))
        bars = feed.fetch_daily_bars(DXY, target=date(2026, 12, 28))
        self.assertEqual(bars[0], {"date": date(2026, 12, 24), "close": 106.29})

    def test_reject_duplicate_evening_prices_across_all_windows(self, get):
        shadow = (21, 0, EVENING[2], None, *EVENING[4:])
        get.return_value = response(FRIDAY, SUNDAY, shadow, EVENING)
        with self.assertRaisesRegex(feed.DataUnavailable, "evening quote duplicated"):
            feed.fetch_daily_bars(DXY, target=MONDAY)
        self.assertIn("range=1mo", get.call_args.args[0])

    def test_missing_weekday_is_not_a_weekend_placeholder(self, get):
        get.return_value = response(FRIDAY, (21, *SUNDAY[1:]), (22, *DAILY[1:]))
        with self.assertRaises(feed.DataUnavailable):
            feed.fetch_daily_bars(DXY, target=date(2026, 12, 22))

    def test_next_session_duplicated_into_day_is_retried(self, get):
        shadow = (21, 0, EVENING[2], None, *EVENING[4:])
        for symbol in (DXY, "NQ=F", "GC=F", "CL=F"):
            with self.subTest(symbol=symbol):
                get.reset_mock()
                get.side_effect = [response(FRIDAY, shadow, EVENING), response(FRIDAY, DAILY)]
                bars = feed.fetch_daily_bars(symbol, target=MONDAY)
                self.assertEqual(bars[1]["open"], 106.43)
                self.assertEqual(get.call_count, 2)
                params = parse_qs(urlsplit(get.call_args_list[0].args[0]).query)
                cutoff = datetime.fromtimestamp(int(params["period2"][0]), feed.TIMEZONE)
                self.assertEqual(cutoff, datetime(2026, 12, 21, 18, tzinfo=feed.TIMEZONE))

    def test_quiet_market_same_open_but_distinct_range(self, get):
        get.return_value = response(FRIDAY, (21, 0, 106.182, None, 107, 105, 0), EVENING)
        self.assertEqual(feed.fetch_daily_bars(DXY, target=MONDAY)[1]["open"], 106.182)
