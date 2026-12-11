"""Select the target date for the canonical daily-market workflow."""

import os
from datetime import date, datetime

from scripts.fetch_data import SNAPSHOT_TIME, TIMEZONE


def resolve_market_date(event: str, target: str, now: datetime) -> date | None:
    local = now.astimezone(TIMEZONE)
    if event == "schedule" and local.time() < SNAPSHOT_TIME:
        return None
    return date.fromisoformat(target) if target else local.date()


if __name__ == "__main__":
    target = resolve_market_date(
        os.environ["GITHUB_EVENT_NAME"], os.environ.get("TARGET_DATE", ""), datetime.now(TIMEZONE)
    )
    if target is None:
        print("Skipping native recovery before the 20:10 New York snapshot.")
    else:
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print(f"date={target.isoformat()}", file=output)
        print(f"Market date: {target}")
