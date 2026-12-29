"""Run the idempotent Daily Market Tracker update."""

from __future__ import annotations

import argparse
import csv
import logging
import os
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

from evening_quote import restore
from fetch_data import MarketClosed, PROVISIONAL_SOURCE, SNAPSHOT_TIME, TIMEZONE, fetch_record
from generate_fingerprint import generate
from interactive_fingerprint import export_svg
from history import HistoryValidationError, FIELDNAMES, append_record, read_history, validate_record

PROJECT_ROOT = Path(__file__).resolve().parents[1]
HISTORY_PATH = PROJECT_ROOT / "data" / "history.csv"


def correct_provisional(record: dict[str, str]) -> None:
    """Stage both figures and publish the final row last so interrupted repairs can retry."""
    validate_record(record)
    day = record["date"]
    with tempfile.TemporaryDirectory(dir=PROJECT_ROOT) as directory:
        stage = Path(directory)
        staged_history = stage / "history.csv"
        # Preserve the exact bytes of all other records, including quoted or multiline fields.
        with HISTORY_PATH.open(encoding="utf-8", newline="") as source:
            lines = source.readlines()
        reader = csv.reader(lines)
        start = 0
        for fields in reader:
            if fields[:2] == [day, PROVISIONAL_SOURCE]:
                break
            start = reader.line_num
        else:
            raise ValueError(f"Missing provisional observation for {day}.")
        with staged_history.open("w", encoding="utf-8", newline="") as output:
            output.writelines(lines[:start])
            csv.DictWriter(output, FIELDNAMES, lineterminator="\n").writerow(record)
            output.writelines(lines[reader.line_num:])
        png = generate(day, stage / f"{day}.png", staged_history)
        svg = export_svg(day, staged_history, stage)
        figures = PROJECT_ROOT / "figures"
        figures.mkdir(exist_ok=True)
        for asset in (png, svg):
            asset.replace(figures / asset.name)
        staged_history.replace(HISTORY_PATH)


def main(target_date: date | None = None, evening_snapshot: bool = False) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    now = datetime.now(TIMEZONE)
    target_date = target_date or now.date()
    evening = target_date == now.date() and now.time() >= SNAPSHOT_TIME
    quote_file = os.getenv("EVENING_QUOTE_FILE") if evening_snapshot else None
    recovery = (bool(quote_file) and target_date == now.date() - timedelta(days=1)
                and now.time() < SNAPSHOT_TIME)
    if evening_snapshot and not (evening or recovery):
        logging.error("Evening collection outside the evening or next-day recovery window.")
        return 1
    date_text = target_date.isoformat()
    try:
        history = read_history(HISTORY_PATH)
    except HistoryValidationError as error:
        logging.error("Invalid data/history.csv: %s", error)
        return 1
    existing = next((row for row in history if row["date"] == date_text), None)
    correcting = evening_snapshot and existing is not None and existing["source"] == PROVISIONAL_SOURCE
    if existing and not correcting:
        logging.info("Skipping %s: record already exists in data/history.csv.", date_text)
        try:
            if not (PROJECT_ROOT / "figures" / f"{date_text}.png").exists():
                generate(date_text)
            if not (PROJECT_ROOT / "figures" / f"{date_text}.svg").exists():
                export_svg(date_text)
        except ValueError as error:
            if "NA" not in existing.values():
                logging.error("Could not repair fingerprint: %s", error)
                return 1
            logging.warning("Figure unavailable for migrated data: %s", error)
        return 0

    try:
        if quote_file:
            bitcoin = restore(Path(quote_file), target_date, now)
            record = fetch_record(target_date, bitcoin=bitcoin)
        else:
            record = fetch_record(target_date)
    except MarketClosed as error:
        logging.info("Skipping %s: %s", date_text, error)
        return 0
    except Exception as error:
        logging.exception("Could not fetch complete Yahoo Finance data: %s", error)
        return 1

    try:
        if correcting:
            correct_provisional(record)
            logging.info("Corrected provisional observation and figures for %s.", date_text)
            return 0
        if target_date == now.date() and not evening:
            record["source"] = PROVISIONAL_SOURCE
        append_record(HISTORY_PATH, record)
        figure = generate(date_text)
        export_svg(date_text)
    except (HistoryValidationError, ValueError) as error:
        logging.error("Could not update history or generate fingerprint: %s", error)
        return 1
    logging.info("Added %s and wrote %s.", HISTORY_PATH, figure)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fetch, store, and render one market day.")
    parser.add_argument("--date", type=date.fromisoformat, default=None, help="ISO date to backfill.")
    parser.add_argument("--evening-snapshot", action="store_true",
                        help="Finalize a provisional observation during today's evening run.")
    args = parser.parse_args()
    raise SystemExit(main(args.date, args.evening_snapshot))
