"""Accumulate verified opening pairs for the current New York trading date."""

import json
import logging
import sys
from datetime import datetime, time
from pathlib import Path

from fetch_data import (INSTRUMENTS, TIMEZONE, DataUnavailable, fetch_daily_bars,
                        is_us_market_holiday, eligible_open, valid_previous_date,
                        saved_openings)


def market_day(now: datetime):
    local = now.astimezone(TIMEZONE)
    day = local.date()
    if (day.weekday() < 5 and not is_us_market_holiday(day)
            and time(8, 45) <= local.time() < time(17)):
        return day
    return None


def capture(now: datetime, path: Path | None = None) -> dict | None:
    day = market_day(now)
    if day is None:
        return None
    local = now.astimezone(TIMEZONE)
    bars = saved_openings(path, day, as_of=local) if path else {}
    for key, _, symbol in INSTRUMENTS:
        if key == "bitcoin" or symbol in bars or not eligible_open(symbol, local):
            continue
        try:
            prior, current = fetch_daily_bars(symbol, target=day, recover=True)
        except DataUnavailable as error:
            logging.warning("%s: %s", symbol, error)
            continue
        if valid_previous_date(symbol, prior["date"], day) and current["date"] == day:
            bars[symbol] = {"previous_date": prior["date"].isoformat(),
                            "previous_close": prior["close"], "open": current["open"],
                            "captured_at": local.isoformat()}
        else:
            logging.warning("%s: ignored unexpected session dates", symbol)
    if not bars:
        raise DataUnavailable("no verified daytime opening pairs")
    return {"date": day.isoformat(), "captured_at": local.isoformat(), "bars": bars}


if __name__ == "__main__":
    now = datetime.now(TIMEZONE)
    day = market_day(now)
    if day is None:
        print("Outside the daytime capture window.")
    elif sys.argv[1] == "--date":
        with open(sys.argv[2], "a", encoding="utf-8") as output:
            print(f"date={day}", file=output)
    else:
        path = Path(sys.argv[1])
        snapshot = capture(now, path)
        if market_day(datetime.now(TIMEZONE)) != day:
            raise DataUnavailable("capture ran past the session cutoff")
        path.write_text(json.dumps(snapshot), encoding="utf-8")
        print(f"Saved {len(snapshot['bars'])} opening pairs for {day}")
        missing = [symbol for _, _, symbol in INSTRUMENTS
                   if eligible_open(symbol, now) and symbol not in snapshot["bars"]]
        if missing:
            print("::warning::Missing eligible opening pairs for " + str(day) + ": " + ", ".join(missing))
        for symbol, item in snapshot["bars"].items():
            print(f"{symbol}: prior {item['previous_date']}, captured {item['captured_at']}")
        with open(sys.argv[2], "a", encoding="utf-8") as output:
            print(f"date={day}", file=output)
