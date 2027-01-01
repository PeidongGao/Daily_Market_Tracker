"""Delayed futures at the 2026 year-end. Never substitute a close for an open."""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import capture_opens
import daily_pipeline as pipeline
import fetch_data as feed
from history import read_history
from scripts.resolve_market_date import complete, resolve_market_date

DAY = date(2026, 12, 31)
PREV = DAY - timedelta(days=1)
FUTURES = {"NQ=F", "GC=F", "CL=F"}


class Clock(datetime):
    local = None

    @classmethod
    def now(cls, tz):
        return cls.local.astimezone(tz)


class DelayedFutures(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.daytime = self.root / "opens.json"
        self.recovery = self.root / "recovery.json"
        self.btc = self.root / "btc.json"
        self.history = self.root / "data/history.csv"
        self.unavailable = FUTURES.copy()
        self.requested = set()
        self.minutes = {}
        self.btc.write_text(json.dumps({
            "symbol": "BTC-USD", "date": str(DAY), "quoted_at": "2027-01-01T01:10:33Z",
            "sampled_at": "2027-01-01T01:10:37Z", "open_date": "2027-01-01",
            "open": 49322.4375, "current": 49192.86,
        }))
        for mock in (
            patch.dict(os.environ, SESSION_OPEN_FILE=str(self.daytime),
                       RECOVERED_OPEN_FILE=str(self.recovery), EVENING_QUOTE_FILE=str(self.btc)),
            patch.object(feed, "get_json", side_effect=self.get),
            patch.object(feed, "datetime", Clock), patch.object(pipeline, "datetime", Clock),
            patch.object(pipeline, "PROJECT_ROOT", self.root), patch.object(pipeline, "HISTORY_PATH", self.history),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    def get(self, url):
        symbol = urlsplit(url).path.split("/")[-1]
        self.assertNotEqual(symbol, "BTC-USD")
        self.requested.add(symbol)
        interval = parse_qs(urlsplit(url).query)["interval"][0]
        quote = {}
        result = {"meta": {"symbol": symbol, "dataGranularity": interval, "regularMarketPrice": 120},
                  "indicators": {"quote": [quote]}}
        if interval == "1d":
            result["timestamp"] = [datetime(d.year, d.month, d.day, tzinfo=feed.TIMEZONE).timestamp()
                                   for d in (PREV, DAY)]
            opening = 0 if symbol in self.unavailable else 101
            quote.update(open=[99, opening], close=[100, 120], high=[100, 0 if not opening else 120],
                         low=[98, opening])
        elif interval in self.minutes:
            result["timestamp"] = [datetime(2026, 12, 30, 18, tzinfo=feed.TIMEZONE).timestamp()]
            quote.update(open=[self.minutes[interval]])
        return {"chart": {"result": [result]}}

    def at(self, local):
        Clock.local = datetime.fromisoformat(local).replace(tzinfo=feed.TIMEZONE)
        self.requested.clear()
        return Clock.local

    def test_daytime_can_rescue_only_matching_exact_minutes(self):
        self.minutes = {"1m": 101, "5m": 102}
        data = capture_opens.capture(self.at("2026-12-31T09:45"))
        self.assertTrue(FUTURES.isdisjoint(data["bars"]))
        self.minutes["5m"] = 101
        data = capture_opens.capture(self.at("2026-12-31T11:45"))
        self.assertEqual(len(data["bars"]), 8)
        self.assertEqual(data["bars"]["NQ=F"]["open"], 101)

    def test_year_boundary_partial_results_survive_separate_attempts(self):
        data = capture_opens.capture(self.at("2026-12-31T16:15"))
        self.assertEqual(len(data["bars"]), 5)
        self.daytime.write_text(json.dumps(data))
        self.at("2026-12-31T20:11")
        with self.assertLogs(level="ERROR") as log:
            self.assertEqual(pipeline.main(DAY, True), 1)
        self.assertIn("NQ=F, GC=F, CL=F", " ".join(log.output))
        self.assertEqual(self.requested, FUTURES)
        self.assertFalse(self.history.exists())
        self.assertFalse(self.recovery.exists())
        self.unavailable = {"NQ=F"}
        self.at("2026-12-31T22:25")
        self.assertEqual(pipeline.main(DAY, True), 1)
        self.assertFalse(self.history.exists())
        self.assertFalse((self.root / "figures").exists())
        self.assertEqual(set(feed.saved_openings(self.recovery, DAY, recovery=True)), {"GC=F", "CL=F"})
        self.assertFalse(feed.saved_openings(self.recovery, DAY))
        self.assertFalse(feed.saved_openings(self.recovery, DAY, recovery=True,
                                             as_of=self.at("2026-12-31T21:00")))
        self.assertFalse(feed.saved_openings(self.recovery, PREV, recovery=True))
        self.unavailable = {"GC=F", "CL=F"}
        self.at("2027-01-01T00:35")
        with patch.object(pipeline, "generate"), patch.object(pipeline, "export_svg"):
            self.assertEqual(pipeline.main(DAY, True), 0)
        self.assertEqual(self.requested, {"NQ=F"})
        row, = read_history(self.history)
        self.assertEqual(row["date"], "2026-12-31")
        self.assertEqual(row["bitcoin_current"], "49192.860000")
        self.assertEqual(row["bitcoin_change_pct"], "-0.262715")
        for key, _, symbol in feed.INSTRUMENTS:
            if symbol in FUTURES:
                self.assertEqual(row[key + "_gap_pct"], "1.000000")
        self.assertFalse(complete(DAY, self.root))
        (self.root / "figures").mkdir()
        for suffix in ("png", "svg"):
            (self.root / f"figures/{DAY}.{suffix}").write_bytes(b"existing")
        self.assertTrue(complete(DAY, self.root))

    def test_overnight_schedule_never_starts_another_evening_snapshot(self):
        for local, expected in [("2027-01-01T00:35", DAY), ("2027-01-01T03:35", DAY),
                                ("2027-01-01T20:10", None), ("2027-01-02T00:35", None),
                                ("2026-07-09T00:35", date(2026, 7, 8))]:
            self.assertEqual(resolve_market_date("schedule", "", self.at(local),
                                                 replay=True, overnight_only=True), expected)
