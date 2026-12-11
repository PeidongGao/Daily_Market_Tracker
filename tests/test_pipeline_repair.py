import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import daily_pipeline
from history import FIELDNAMES, append_record, read_history


class ExistingRecordRepairTests(unittest.TestCase):
    def test_existing_record_repairs_png_without_fetching_or_appending(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "figures").mkdir()
            (root / "figures/2026-11-05.svg").write_text("existing svg")
            with patch.object(daily_pipeline, "PROJECT_ROOT", root), patch.object(daily_pipeline, "read_history", return_value=[{"date": "2026-11-05"}]), patch.object(daily_pipeline, "generate") as png, patch.object(daily_pipeline, "export_svg") as svg, patch.object(daily_pipeline, "fetch_record") as fetch, patch.object(daily_pipeline, "append_record") as append:
                self.assertEqual(daily_pipeline.main(date(2026, 11, 5)), 0)
                png.assert_called_once_with("2026-11-05")
                svg.assert_not_called()
                fetch.assert_not_called()
                append.assert_not_called()

    def test_primary_finalizes_only_a_same_day_provisional_row(self):
        day = date(2027, 1, 5)
        early = dict.fromkeys(FIELDNAMES, "1.000000")
        early.update(date=day.isoformat(), source="Yahoo Finance")
        final = dict(early, bitcoin_open="2", bitcoin_current="3", bitcoin_change_pct="50")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            history = root / "data/history.csv"
            figures = root / "figures"
            previous = dict(early, date="2027-01-04", source='custom, "quoted"')
            append_record(history, previous)
            original = history.read_bytes()
            with (
                patch.object(daily_pipeline, "PROJECT_ROOT", root),
                patch.object(daily_pipeline, "HISTORY_PATH", history),
                patch.object(daily_pipeline, "datetime") as clock,
                patch.object(daily_pipeline, "fetch_record", side_effect=[early.copy(), final, final]) as fetch,
            ):
                clock.now.return_value = datetime.fromisoformat("2027-01-05T09:49:00-05:00")
                self.assertEqual(daily_pipeline.main(day, evening_snapshot=True), 1)
                with patch.object(daily_pipeline, "generate"), patch.object(daily_pipeline, "export_svg"):
                    self.assertEqual(daily_pipeline.main(day), 0)
                self.assertEqual(read_history(history)[-1]["source"], daily_pipeline.PROVISIONAL_SOURCE)
                figures.mkdir()
                assets = [figures / f"{day}.{ext}" for ext in ("png", "svg")]
                for path in assets:
                    path.write_bytes(b"early")

                clock.now.return_value = datetime.fromisoformat("2027-01-05T20:10:00-05:00")
                self.assertEqual(daily_pipeline.main(day), 0)  # ordinary manual retry
                provisional = history.read_bytes()
                with patch.object(daily_pipeline, "export_svg", side_effect=ValueError("render failure")):
                    self.assertEqual(daily_pipeline.main(day, evening_snapshot=True), 1)
                self.assertEqual(history.read_bytes(), provisional)
                self.assertTrue(all(path.read_bytes() == b"early" for path in assets))
                self.assertEqual(daily_pipeline.main(day, evening_snapshot=True), 0)
                self.assertEqual(read_history(history), [previous, final])
                self.assertTrue(history.read_bytes().startswith(original))
                self.assertTrue(assets[0].read_bytes().startswith(b"\x89PNG"))
                svg_values = ET.parse(assets[1]).getroot().attrib["data-fingerprint-values"]
                self.assertEqual(json.loads(svg_values)[4], float(final["bitcoin_change_pct"]))
                self.assertEqual(daily_pipeline.main(day, evening_snapshot=True), 0)

                clock.now.return_value = datetime.fromisoformat("2027-01-06T20:10:00-05:00")
                self.assertEqual(daily_pipeline.main(day, evening_snapshot=True), 1)
                self.assertEqual(fetch.call_count, 3)
