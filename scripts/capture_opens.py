"""Save daily bars for evening fallback without writing history or sampling BTC."""

import json
import logging
import sys
from datetime import datetime, time
from pathlib import Path

from fetch_data import (INSTRUMENTS, TIMEZONE, DataUnavailable, fetch_daily_bars,
                        is_us_market_holiday, previous_session)


def capture(now: datetime) -> dict | None:
    local = now.astimezone(TIMEZONE)
    day = local.date()
    if (day.weekday() >= 5 or is_us_market_holiday(day)
            or not time(9, 35) <= local.time() < time(17)):
        return None
    bars = {}
    for key, _, symbol in INSTRUMENTS:
        if key == "bitcoin":
            continue
        try:
            prior, current = fetch_daily_bars(symbol, target=day)
        except DataUnavailable as error:
            logging.warning("%s: %s", symbol, error)
            continue
        if prior["date"] == previous_session(day) and current["date"] == day:
            bars[symbol] = {"previous_date": prior["date"].isoformat(),
                            "previous_close": prior["close"], "open": current["open"]}
    if not bars:
        raise DataUnavailable("no verified daytime opening pairs")
    return {"date": day.isoformat(), "captured_at": local.isoformat(), "bars": bars}


if __name__ == "__main__":
    snapshot = capture(datetime.now(TIMEZONE))
    if snapshot and datetime.now(TIMEZONE).time() < time(17):
        Path(sys.argv[1]).write_text(json.dumps(snapshot), encoding="utf-8")
        print(f"Saved {len(snapshot['bars'])} opening pairs for {snapshot['date']}")
        with open(sys.argv[2], "a", encoding="utf-8") as output:
            print(f"date={snapshot['date']}", file=output)
    else:
        print("Outside the daytime capture window.")
