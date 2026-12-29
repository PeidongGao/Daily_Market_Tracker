"""Freeze the first valid evening BTC observation independently of the eight opens."""

import json
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from fetch_data import (TIMEZONE, SNAPSHOT_TIME, PROVISIONAL_SOURCE, DataUnavailable, _chart_result, _price,
                        bitcoin_change_fields, fetch_daily_bars, is_us_market_holiday)
from history import read_history


def validate(quote: dict, day: date, now: datetime) -> date:
    if not isinstance(quote, dict) or quote.get("symbol") != "BTC-USD":
        raise DataUnavailable("Unexpected evening quote")
    stamp = datetime.fromisoformat(quote["quoted_at"])
    sampled = datetime.fromisoformat(quote["sampled_at"])
    if stamp.tzinfo is None or sampled.tzinfo is None:
        raise DataUnavailable("Missing timezone on BTC observation")
    local = sampled.astimezone(TIMEZONE)
    utc_day = stamp.astimezone(UTC).date()
    if (day.weekday() >= 5 or is_us_market_holiday(day)
            or quote["date"] != day.isoformat() or local.date() != day
            or local.time() < SNAPSHOT_TIME or sampled > now
            or not timedelta(0) <= sampled - stamp <= timedelta(minutes=5)
            or stamp.astimezone(TIMEZONE).date() != day
            or utc_day != sampled.astimezone(UTC).date()
            or quote["open_date"] != utc_day.isoformat()):
        raise DataUnavailable("Stale or mismatched BTC observation")
    _price(quote["current"])
    if "open" in quote:
        _price(quote["open"])
    return utc_day


def restore(path: Path, day: date, now: datetime) -> dict:
    quote = json.loads(path.read_text(encoding="utf-8"))
    utc_day = validate(quote, day, now)
    if "open" in quote:
        bars = [{"date": utc_day, "open": _price(quote["open"])}]
    else:
        bars = fetch_daily_bars("BTC-USD", UTC, require_close=False, target=utc_day)
    fields = bitcoin_change_fields(bars, _price(quote["current"]), utc_day)
    print(f"BTC for {day} quoted {quote['quoted_at']} against {quote['open_date']} UTC open")
    return fields


def prepare(path: Path, day: date, now: datetime) -> bool:
    local = now.astimezone(TIMEZONE)
    if day.weekday() >= 5 or is_us_market_holiday(day):
        return False
    if path.exists():
        validate(json.loads(path.read_text(encoding="utf-8")), day, now)
        return False
    if local.date() != day or local.time() < SNAPSHOT_TIME:
        raise DataUnavailable(f"No saved BTC observation for {day}. Refusing a different session.")
    utc_day = now.astimezone(UTC).date()

    def parse(result):
        meta = result["meta"]
        stamp = datetime.fromtimestamp(meta["regularMarketTime"], UTC)
        if (meta["symbol"] != "BTC-USD" or stamp.date() != utc_day
                or abs((now - stamp).total_seconds()) > 300):
            raise DataUnavailable("Wrong or stale BTC quote")
        return stamp, _price(meta["regularMarketPrice"])

    stamp, price = _chart_result("BTC-USD", {"range": "1d", "interval": "1m",
                                             "includePrePost": "false"}, parse)
    sampled = datetime.now(UTC)
    quote = {"symbol": "BTC-USD", "date": day.isoformat(), "quoted_at": stamp.isoformat(),
             "sampled_at": sampled.isoformat(), "open_date": utc_day.isoformat(),
             "current": price}
    try:
        bars = fetch_daily_bars("BTC-USD", UTC, require_close=False, target=utc_day)
        quote["open"] = bars[0]["open"]
    except DataUnavailable:
        # The current price cannot be recovered later, the dated UTC open can.
        print(f"BTC open for {utc_day} pending. Preserving the live price.")
    validate(quote, day, sampled)
    path.write_text(json.dumps(quote), encoding="utf-8")
    print(f"Saved BTC for {day} quoted {stamp.isoformat()}")
    return True


if __name__ == "__main__":
    day = date.fromisoformat(sys.argv[1])
    rows = read_history(Path("data/history.csv"))
    if not any(r["date"] == str(day) and r["source"] != PROVISIONAL_SOURCE for r in rows):
        if prepare(Path(sys.argv[2]), day, datetime.now(UTC)):
            with open(sys.argv[3], "a", encoding="utf-8") as out:
                print("created=true", file=out)
