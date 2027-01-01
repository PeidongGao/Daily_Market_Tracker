"""Fetch one trading day's opening gaps from Yahoo Finance."""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import time
from datetime import UTC, date, datetime, time as clock_time, timedelta, tzinfo
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

TIMEZONE = ZoneInfo("America/New_York")
SNAPSHOT_TIME = clock_time(20, 10)
PROVISIONAL_SOURCE = "Yahoo Finance (provisional)"
YAHOO_HOSTS = ("https://query1.finance.yahoo.com", "https://query2.finance.yahoo.com")

# key, display label, Yahoo Finance symbol
INSTRUMENTS = (
    ("sp500", "S&P 500", "^GSPC"),
    ("nasdaq100", "Nasdaq-100 Futures", "NQ=F"),
    ("dow", "Dow Jones Industrial Average", "^DJI"),
    ("vix", "VIX", "^VIX"),
    ("bitcoin", "Bitcoin", "BTC-USD"),
    ("gold", "Gold Futures", "GC=F"),
    ("tnx", "U.S. 10-Year Treasury Yield", "^TNX"),
    ("dxy", "U.S. Dollar Index", "DX-Y.NYB"),
    ("wti", "WTI Crude Oil", "CL=F"),
)


class DataUnavailable(RuntimeError):
    """Yahoo Finance did not return usable data."""


class MarketClosed(RuntimeError):
    """The requested date is not a U.S. equity trading day."""


def business_today() -> date:
    return datetime.now(TIMEZONE).date()


def _observed(day: date) -> date:
    if day.weekday() == 5:
        return day - timedelta(days=1)
    if day.weekday() == 6:
        return day + timedelta(days=1)
    return day


def _nth_weekday(year: int, month: int, weekday: int, occurrence: int) -> date:
    day = date(year, month, 1)
    return day + timedelta(days=(weekday - day.weekday()) % 7 + 7 * (occurrence - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    if month == 12:
        day = date(year + 1, 1, 1) - timedelta(days=1)
    else:
        day = date(year, month + 1, 1) - timedelta(days=1)
    return day - timedelta(days=(day.weekday() - weekday) % 7)


def _easter_sunday(year: int) -> date:
    """Return Gregorian Easter using the Meeus/Jones/Butcher calculation."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def is_us_market_holiday(target_date: date) -> bool:
    """Return whether target_date is a regular NYSE full-day holiday.

    Rare one-off exchange closures are intentionally not guessed: Yahoo data
    must be present on any date not listed here.
    """
    year = target_date.year
    holidays = {
        _observed(date(year, 1, 1)),
        _nth_weekday(year, 1, 0, 3),
        _nth_weekday(year, 2, 0, 3),
        _easter_sunday(year) - timedelta(days=2),
        _last_weekday(year, 5, 0),
        _observed(date(year, 7, 4)),
        _nth_weekday(year, 9, 0, 1),
        _nth_weekday(year, 11, 3, 4),
        _observed(date(year, 12, 25)),
        _observed(date(year + 1, 1, 1)),
    }
    if year >= 2022:
        holidays.add(_observed(date(year, 6, 19)))
    return target_date in holidays


def get_json(url: str, attempts: int = 3, timeout: int = 20) -> dict:
    last_error: Exception | None = None
    for attempt in range(attempts):
        request = Request(url, headers={"User-Agent": "daily-market-tracker/1.0"})
        try:
            with urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as error:
            last_error = error
            if attempt < attempts - 1:
                time.sleep(1.5 * (attempt + 1))
    raise DataUnavailable(f"Yahoo request failed: {last_error}") from last_error


def _chart_result(symbol: str, params: dict, parse):
    """Accept a host only after its data passes the caller's checks."""
    errors = []
    for host in YAHOO_HOSTS:
        try:
            url = f"/v8/finance/chart/{symbol}?{urlencode(params)}"
            payload = get_json(host + url)
            chart = payload.get("chart") or {}
            if chart.get("error") or not chart.get("result"):
                raise DataUnavailable(chart.get("error") or "no chart data")
            return parse(chart["result"][0])
        except (DataUnavailable, AttributeError, IndexError, KeyError, TypeError,
                ValueError, OverflowError, OSError) as error:
            errors.append(f"{host} ({params.get('range', 'session window')}): {error}")
            logging.warning("%s: %s", symbol, errors[-1])
    raise DataUnavailable(f"{symbol}: " + "; ".join(errors))


def _price(value) -> float:
    price = float(value)
    if not math.isfinite(price) or price <= 0:
        raise DataUnavailable("invalid price")
    return price


def previous_session(day: date) -> date:
    day -= timedelta(days=1)
    while day.weekday() >= 5 or is_us_market_holiday(day):
        day -= timedelta(days=1)
    return day


# These are the exact first bars used by the fallback, in New York time.
# Never substitute the first available quote after a missing opening minute.
_INTRADAY_OPENS = {
    "^GSPC": (0, 9, 30), "^DJI": (0, 9, 30),
    "^VIX": (0, 3, 15), "^TNX": (0, 8, 20),
    "NQ=F": (1, 18, 0), "CL=F": (1, 18, 0), "GC=F": (1, 18, 0),
    "DX-Y.NYB": (1, 19, 45),
}


def _intraday_open(symbol: str, target: date) -> float:
    """Require the same opening print in the 1m and 5m series."""
    offset, hour, minute = _INTRADAY_OPENS[symbol]
    if offset and target.weekday() == 0:
        # Sunday session times / contract rolls can differ from weekday bars.
        raise DataUnavailable("Sunday opening requires a daily observation")
    start = datetime.combine(target - timedelta(days=offset), clock_time(hour, minute), TIMEZONE)
    stamp = int(start.timestamp())

    def opening(interval):
        def parse(result):
            meta = result["meta"]
            if meta["symbol"] != symbol or meta["dataGranularity"] != interval:
                raise DataUnavailable("wrong intraday instrument or interval")
            times = result.get("timestamp") or []
            if not times:
                raise DataUnavailable(f"no {interval} bars for {start.isoformat()}")
            opens = result["indicators"]["quote"][0]["open"]
            if len(times) != len(opens) or times.count(stamp) != 1:
                raise DataUnavailable(f"missing or duplicate opening minute {start.isoformat()}")
            return _price(opens[times.index(stamp)])

        params = {"period1": stamp - 900, "period2": stamp + 1800,
                  "interval": interval, "includePrePost": "false"}
        return _chart_result(symbol, params, parse)

    price = opening("1m")
    if price != opening("5m"):
        raise DataUnavailable(f"conflicting opening prices for {symbol} on {target}")
    logging.info("%s: verified %s open on 1m and 5m bars", symbol, start.isoformat())
    return price


def eligible_open(symbol: str, local: datetime) -> bool:
    """Cash indices wait for their regular opens, even if overnight prices exist."""
    start = clock_time(9, 45) if symbol in ("^GSPC", "^DJI") else clock_time(8, 45)
    return symbol in _INTRADAY_OPENS and start <= local.time() < clock_time(17)


def valid_previous_date(symbol: str, prior: date, target: date) -> bool:
    previous = previous_session(target)
    # Some contracts have a dated daily bar on a U.S. stock exchange holiday.
    if symbol.endswith("=F") or symbol == "DX-Y.NYB":
        return previous <= prior < target and prior.weekday() < 5
    return prior == previous


def _valid_capture(local: datetime, target: date, recovery: bool) -> bool:
    if recovery:
        # After midnight, the job may still be resolving yesterday's exact daily bars.
        return (datetime.combine(target, SNAPSHOT_TIME, TIMEZONE) <= local
                < datetime.combine(target + timedelta(days=1), SNAPSHOT_TIME, TIMEZONE))
    return local.date() == target and clock_time(8, 45) <= local.time() < clock_time(17)


def saved_openings(path, target: date, *, as_of: datetime | None = None,
                   recovery: bool = False) -> dict:
    """Keep only the requested date and each instrument's own valid capture time."""
    try:
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
        captured = datetime.fromisoformat(data["captured_at"])
        if captured.tzinfo is None:
            return {}
        local = captured.astimezone(TIMEZONE)
        if (data["date"] != target.isoformat() or not _valid_capture(local, target, recovery)
                or (as_of is not None and local > as_of)
                or not isinstance(data["bars"], dict)):
            return {}
    except FileNotFoundError:
        return {}
    except (KeyError, ValueError, TypeError, OSError, OverflowError) as exc:
        logging.warning("Ignoring unreadable session cache: %s", exc)
        return {}

    verified = {}
    for symbol, item in data["bars"].items():
        try:
            stamp = datetime.fromisoformat(item["captured_at"])
            if stamp.tzinfo is None:
                continue
            stamp = stamp.astimezone(TIMEZONE)
            prior = date.fromisoformat(item["previous_date"])
            if (not _valid_capture(stamp, target, recovery) or stamp > local
                    or symbol not in _INTRADAY_OPENS
                    or (not recovery and not eligible_open(symbol, stamp))
                    or not valid_previous_date(symbol, prior, target)):
                continue
            verified[symbol] = {"captured_at": stamp.isoformat(), "previous_date": prior.isoformat(),
                                "previous_close": _price(item["previous_close"]),
                                "open": _price(item["open"])}
        except (KeyError, ValueError, TypeError, OverflowError, DataUnavailable) as exc:
            logging.warning("%s: ignoring invalid opening pair: %s", symbol, exc)
    return verified


def _saved_pair(symbol: str, target: date, recovered: dict | None = None) -> list[dict[str, float | date]] | None:
    path = os.environ.get("SESSION_OPEN_FILE")
    item = saved_openings(path, target).get(symbol) if path else None
    if not item and recovered:
        item = recovered.get(symbol)
    if not item:
        return None
    logging.info("%s: using opening pair captured at %s", symbol, item["captured_at"])
    return [{"date": date.fromisoformat(item["previous_date"]), "close": item["previous_close"]},
            {"date": target, "open": item["open"]}]


def fetch_daily_bars(
    symbol: str, bar_timezone: tzinfo = TIMEZONE, require_close: bool = True,
    *, target: date | None = None, recover: bool = False,
) -> list[dict[str, float | date]]:
    """Check the requested session before accepting a daily chart."""
    prior_closes: set[tuple[date, float]] = set()
    overnight = symbol.endswith("=F") or symbol == "DX-Y.NYB"

    def parse(result):
        reported_symbol = (result.get("meta") or {}).get("symbol")
        if reported_symbol is not None and reported_symbol != symbol:
            raise DataUnavailable(f"unexpected daily instrument {reported_symbol}")
        quote = result["indicators"]["quote"][0]
        timestamps = result.get("timestamp") or []
        opens = quote.get("open") or []
        closes = quote.get("close") or []
        if len(timestamps) != len(opens) or (require_close and len(closes) != len(opens)):
            raise DataUnavailable("inconsistent daily price arrays")
        times = [datetime.fromtimestamp(t, bar_timezone) for t in timestamps]
        days = [t.date() for t in times]
        if target is not None:
            # Futures and DXY can append the next session's live quote on the
            # same NY evening. Never use it in place of the earlier daily bar.
            matches = [i for i, t in enumerate(times) if t.date() == target
                       and not (overnight and t.hour >= 18)]
            if len(matches) != 1:
                raise DataUnavailable(f"expected one {target} bar, latest={max(times, default=None)}")
            i = matches[0]
            if not require_close:
                return [{"date": target, "open": _price(opens[i])}]
            if not i or days[i - 1] >= target or days != sorted(days):
                raise DataUnavailable(f"missing or unordered prior session for {target}")
            prior = i - 1
            # Yahoo can insert empty exchange holidays (e.g. VIX on
            # Christmas) as well as empty weekends. Never jump across a
            # missing trading session, partial quote or real futures bar.
            previous = previous_session(target)
            while prior >= 0 and days[prior] > previous:
                day = days[prior]
                if day.weekday() < 5 and not is_us_market_holiday(day):
                    break
                empty = (all(quote[k][prior] is None for k in ("open", "high", "low", "close")
                             if k in quote)
                         and ("volume" not in quote or quote["volume"][prior] in (None, 0)))
                if not empty:
                    if not (overnight and day.weekday() < 5 and opens[prior] is not None
                            and closes[prior] is not None):
                        raise DataUnavailable(f"unexpected nonempty or partial quote on {day}")
                    _price(opens[prior])
                    break
                prior -= 1
            if prior < 0 or not valid_previous_date(symbol, days[prior], target):
                raise DataUnavailable(f"unexpected prior session for {target}")
            if prior > 0 and days[prior - 1] == days[prior]:
                raise DataUnavailable(f"duplicate prior session for {target}")
            if recover and closes[prior] is not None and valid_previous_date(symbol, days[prior], target):
                prior_closes.add((days[prior], _price(closes[prior])))
            # Some evening responses copy the next live bar into the
            # unfinished daily slot as well as appending it under a late time.
            if overnight and closes[i] is None:
                for j in range(i + 1, len(times)):
                    if (days[j] == target and times[j].hour >= 18
                            and all(quote[k][i] == quote[k][j]
                                    for k in ("open", "high", "low") if k in quote)):
                        raise DataUnavailable(f"evening quote duplicated into {target}")

            if symbol.endswith("=F") and opens[i] == 0:
                raise DataUnavailable(f"zero futures open for {target}")
            if opens[i] is None or closes[prior] is None:
                raise DataUnavailable(f"missing {target} open or {days[prior]} close")
            return [{"date": days[prior], "close": _price(closes[prior])},
                    {"date": target, "open": _price(opens[i])}]

        bars = []
        for i, day in enumerate(days):
            try:
                bar = {"date": day, "open": _price(opens[i])}
                if require_close:
                    bar["close"] = _price(closes[i])
            except (TypeError, ValueError, DataUnavailable):
                continue
            bars.append(bar)
        if not bars:
            raise DataUnavailable(f"Yahoo returned no usable daily bars for {symbol}.")
        return sorted(bars, key=lambda bar: bar["date"])

    windows = [{"range": "10d"}, {"range": "1mo"}]
    if overnight and target is not None:
        # End the request before the next session, even across DST changes.
        end = datetime.combine(target, clock_time(18), TIMEZONE)
        windows.insert(0, {"period1": int((end - timedelta(days=10)).timestamp()),
                           "period2": int(end.timestamp())})
    for window in windows:
        try:
            params = {**window, "interval": "1d", "includePrePost": "false"}
            return _chart_result(symbol, params, parse)
        except DataUnavailable:
            if window != windows[-1]:
                continue
            if not (recover and target and require_close and symbol in _INTRADAY_OPENS):
                raise
            saved = _saved_pair(symbol, target)
            if saved:
                if prior_closes and prior_closes != {(saved[0]["date"], saved[0]["close"])}:
                    raise DataUnavailable(f"{symbol}: conflicting prior close for {target}")
                logging.info("%s: using verified daytime opening pair for %s", symbol, target)
                return saved
            if len(prior_closes) != 1:
                raise
            prior_date, prior_close = next(iter(prior_closes))
            try:
                opening = _intraday_open(symbol, target)
            except DataUnavailable as error:
                raise DataUnavailable(f"{symbol} {target}: daily open unavailable, {error}") from error
            return [{"date": prior_date, "close": prior_close},
                    {"date": target, "open": opening}]


def fetch_current_price(symbol: str) -> float:
    """Use a valid current price, including when the first host returns empty metadata."""
    params = {"range": "1d", "interval": "1m", "includePrePost": "false"}
    return _chart_result(symbol, params, lambda result: _price(result["meta"]["regularMarketPrice"]))


def gap_fields(bars: list[dict[str, float | date]], target_date: date) -> dict[str, float]:
    """Calculate an opening gap against the prior available daily close."""
    target_index = next(
        (index for index, bar in enumerate(bars) if bar["date"] == target_date), None
    )
    if target_index is None or target_index == 0:
        raise DataUnavailable(f"No daily open and prior close available for {target_date.isoformat()}.")
    previous_close = float(bars[target_index - 1]["close"])
    open_ = float(bars[target_index]["open"])
    gap = open_ - previous_close
    return {
        "previous_close": previous_close,
        "open": open_,
        "gap": gap,
        "gap_pct": gap / previous_close * 100,
    }


def bitcoin_change_fields(
    bars: list[dict[str, float | date]], current: float, current_utc_date: date | None = None
) -> dict[str, float]:
    """Calculate Bitcoin's change from the current UTC daily open to its current price."""
    current_utc_date = current_utc_date or datetime.now(UTC).date()
    current_bars = [bar for bar in bars if bar["date"] == current_utc_date]
    if not current_bars:
        raise DataUnavailable(
            f"No valid BTC daily open available for current UTC date "
            f"{current_utc_date.isoformat()}."
        )
    daily_open = float(current_bars[-1]["open"])
    change = current - daily_open
    return {
        "open": daily_open,
        "current": current,
        "change": change,
        "change_pct": change / daily_open * 100,
    }


def _retain_pair(path: Path, target: date, recovered: dict, symbol: str, bars: list) -> None:
    """Keep independent results even when other symbols are still unavailable."""
    now = datetime.now(TIMEZONE)
    if not _valid_capture(now, target, True):
        return
    recovered[symbol] = {
        "previous_date": bars[0]["date"].isoformat(), "previous_close": bars[0]["close"],
        "open": bars[1]["open"], "captured_at": now.isoformat(),
    }
    snapshot = {"date": target.isoformat(), "captured_at": now.isoformat(), "bars": recovered}
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(snapshot), encoding="utf-8")
    temp.replace(path)


def fetch_record(target_date: date, *, bitcoin: dict | None = None) -> dict[str, str]:
    """Fetch nine instruments and return one history.csv-compatible row."""
    if target_date.weekday() >= 5:
        raise MarketClosed(f"{target_date.isoformat()} is a weekend.")
    if is_us_market_holiday(target_date):
        raise MarketClosed(f"{target_date.isoformat()} is a scheduled U.S. market holiday.")

    record = {"date": target_date.isoformat(), "source": "Yahoo Finance"}
    # The evening workflow has a separate cache. Never relax the daytime
    # capture window or take a fresh BTC sample during a next-day replay.
    cache = os.getenv("RECOVERED_OPEN_FILE") if bitcoin is not None else None
    now = datetime.now(TIMEZONE)
    recovered = saved_openings(cache, target_date, as_of=now, recovery=True) if cache else {}
    unavailable = []
    for key, label, symbol in INSTRUMENTS:
        try:
            if key == "bitcoin" and bitcoin is not None:
                values = bitcoin
            elif key == "bitcoin":
                utc_day = datetime.now(UTC).date()
                bars = fetch_daily_bars(symbol, UTC, require_close=False, target=utc_day)
                values = bitcoin_change_fields(bars, fetch_current_price(symbol))
            else:
                bars = _saved_pair(symbol, target_date, recovered)
                if not bars:
                    bars = fetch_daily_bars(symbol, target=target_date, recover=True)
                    if cache:
                        _retain_pair(Path(cache), target_date, recovered, symbol, bars)
                values = gap_fields(bars, target_date)
        except DataUnavailable as error:
            logging.error("%s (%s): %s", label, symbol, error)
            unavailable.append(symbol)
            continue
        for field, value in values.items():
            record[f"{key}_{field}"] = f"{value:.6f}"
    if unavailable:
        raise DataUnavailable(f"{target_date}: missing or invalid prices for {', '.join(unavailable)}")
    return record


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fetch daily opening gaps and Bitcoin's UTC-open-to-current change."
    )
    parser.add_argument("--date", type=date.fromisoformat, default=business_today())
    args = parser.parse_args()
    print(json.dumps(fetch_record(args.date), indent=2))


if __name__ == "__main__":
    main()
