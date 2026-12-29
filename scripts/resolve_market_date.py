"""Select the target date for the canonical daily-market workflow."""

import os
from datetime import date, datetime, timedelta

from scripts.fetch_data import SNAPSHOT_TIME, TIMEZONE, is_us_market_holiday


def resolve_market_date(event: str, target: str, now: datetime, *, replay: bool = False) -> date | None:
    local = now.astimezone(TIMEZONE)
    if event == "schedule" and local.time() < SNAPSHOT_TIME:
        if not replay:
            return None
        day = local.date() - timedelta(days=1)
        return day if day.weekday() < 5 and not is_us_market_holiday(day) else None
    return date.fromisoformat(target) if target else local.date()


if __name__ == "__main__":
    target = resolve_market_date(
        os.environ["GITHUB_EVENT_NAME"], os.environ.get("TARGET_DATE", ""), datetime.now(TIMEZONE),
        replay=os.getenv("ALLOW_SAVED_REPLAY") == "true",
    )
    if target is None:
        print("No eligible recovery session.")
    else:
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print(f"date={target.isoformat()}", file=output)
            if target.weekday() < 5 and not is_us_market_holiday(target):
                print("trading=true", file=output)
        print(f"Market date: {target}")
