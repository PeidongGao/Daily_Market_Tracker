"""Select the target date for the canonical daily-market workflow."""

import os
from datetime import date, datetime, timedelta
from pathlib import Path

from scripts.fetch_data import PROVISIONAL_SOURCE, SNAPSHOT_TIME, TIMEZONE, is_us_market_holiday
from scripts.history import read_history


def resolve_market_date(event: str, target: str, now: datetime, *, replay: bool = False,
                        overnight_only: bool = False) -> date | None:
    local = now.astimezone(TIMEZONE)
    if overnight_only and (event != "schedule" or local.time() >= SNAPSHOT_TIME):
        return None
    if event == "schedule" and local.time() < SNAPSHOT_TIME:
        if not replay:
            return None
        day = local.date() - timedelta(days=1)
        return day if day.weekday() < 5 and not is_us_market_holiday(day) else None
    return date.fromisoformat(target) if target else local.date()


def complete(day: date, root: Path) -> bool:
    """Additional overnight checks do no work for a complete, final session."""
    return (all((root / "figures" / f"{day}.{ext}").is_file() for ext in ("png", "svg"))
            and any(row["date"] == str(day) and row["source"] != PROVISIONAL_SOURCE
                    and "NA" not in row.values() for row in read_history(root / "data/history.csv")))


if __name__ == "__main__":
    overnight = os.getenv("OVERNIGHT_ONLY") == "true"
    target = resolve_market_date(
        os.environ["GITHUB_EVENT_NAME"], os.environ.get("TARGET_DATE", ""), datetime.now(TIMEZONE),
        replay=os.getenv("ALLOW_SAVED_REPLAY") == "true", overnight_only=overnight,
    )
    if target is None:
        print("No eligible recovery session.")
    elif overnight and complete(target, Path.cwd()):
        print(f"Already complete: {target}")
    else:
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print(f"date={target.isoformat()}", file=output)
            if target.weekday() < 5 and not is_us_market_holiday(target):
                print("trading=true", file=output)
        print(f"Market date: {target}")
