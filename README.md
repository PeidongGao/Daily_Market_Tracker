# Daily Market Tracker

Daily Market Tracker 2.0 records opening gaps and current-price changes for
nine indicators, creates a daily Market Fingerprint, and presents the history
in Streamlit. It is an observation tool, not a market-prediction system. It is
a WillGaoLab open-source project.

Read the project [usage disclaimer](DISCLAIMER.md) before using, publishing,
or redistributing generated data or figures.

## Features

- Tracks nine indicators in three groups: Equities, Risk & Sentiment, and
  Macro.
- Collects Yahoo Finance daily close/open data for eight indicators and the
  00:00 UTC open plus current Bitcoin market price for `BTC-USD`.
- Maintains `data/history.csv` as the single source of truth.
- Preserves the original Matplotlib radar/heatmap and PNG generator.
- Adds interactive SVG fingerprints in Streamlit and on the website: historical
  date selection, point/tile details, keyboard focus, zoom, drag, and SVG export.

## Version 2.0

Version 2.0 expands the original six-indicator tracker with the Dow Jones
Industrial Average (`^DJI`), Gold Futures (`GC=F`), and Bitcoin (`BTC-USD`).

- Equities: S&P 500, Nasdaq-100 Futures, Dow Jones Industrial Average
- Risk & Sentiment: VIX, Bitcoin, Gold Futures
- Macro: U.S. 10-Year Treasury Yield, U.S. Dollar Index, WTI Crude Oil

Bitcoin trades continuously, so its observation uses the latest 00:00 UTC
daily open available when the script runs instead of a prior close. The
tracker stores `bitcoin_open`, `bitcoin_current`, `bitcoin_change`, and
`bitcoin_change_pct`, where the current price is Yahoo Finance's current market
price at collection time.

## How 23/5 trading affects the fingerprint

Nasdaq and NYSE Arca added overnight trading for listed equities beginning
Sunday, December 6, 2026 at 9 p.m. Eastern. On a standard trading week the
overnight window runs from 9 p.m. to 4 a.m. Eastern, Sunday through Thursday
nights. Sunday evening's trades carry Monday's trade date. The regular equity
session still opens at 9:30 a.m. and closes at 4 p.m. on full trading days.
See the [Nasdaq launch notice](https://www.nasdaqtrader.com/TraderNews.aspx?id=ETA2026-77)
and [NYSE Arca session rules](https://www.nyse.com/publicdocs/nyse/markets/nyse-arca/rule-interpretations/2026/Extended_Hours_Trading_%28Arca_Equities%29_%2811.10.2026%29.pdf).

Each fingerprint still represents one U.S. equity trade date. The S&P 500
and Dow opening gaps compare the previous cash-index close with the next
regular-session index open. Nasdaq-100 futures follow their own daily bar.
The tracker does not sample overnight equity trades. Its weekday collection
starts at 8:10 p.m. Eastern for the daily report.

## Data and outputs

`data/history.csv` is the single source of truth. It has one row per U.S.
trading day and retains each non-Bitcoin instrument's previous Yahoo Finance
daily close, current daily open, absolute gap, and gap percentage. Bitcoin
instead retains the latest 00:00 UTC daily open available at collection time,
the current Yahoo Finance market price, absolute change, and change percentage.

The tracked Yahoo Finance symbols are `^GSPC`, `^DJI`, `NQ=F`, `^VIX`, `^TNX`,
`DX-Y.NYB`, `CL=F`, `GC=F`, and `BTC-USD`. Fingerprint PNGs in `figures/` are
generated only from the history file.

The migrated history preserves its original `2026-07-15` manual seed and
`2026-07-16` automated record. Later rows are collected automatically from
Yahoo Finance; Bitcoin's current-price values are observed at collection time.

Version 2.0 includes a one-time in-place schema migration. It preserves the
original records and leaves unrecoverable historical Bitcoin live-price fields
as `NA`; all newly appended automated records contain the complete schema.

## Local setup

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

## Repository Structure

```text
Daily_Market_Tracker/
├── app.py                       # Streamlit dashboard
├── data/history.csv             # Single source of truth
├── figures/                     # Generated Market Fingerprints
├── scripts/                     # Fetching, validation, and rendering pipeline
├── .github/workflows/           # Daily GitHub Actions workflow
├── README.md
├── DISCLAIMER.md
└── requirements.txt
```

Fetch a current-day preview without modifying history:

```bash
python scripts/fetch_data.py
```

Run the complete idempotent pipeline:

```bash
python scripts/daily_pipeline.py
```

Backfill one missing U.S. trading day without altering existing records:

```bash
python scripts/daily_pipeline.py --date YYYY-MM-DD
```

Generate a fingerprint for an existing history date:

```bash
python scripts/generate_fingerprint.py --date 2026-07-17
```

Export interactive versions of existing history (no price fetching or history changes):

```bash
python scripts/interactive_fingerprint.py --all
```

A single date can be exported with `--date YYYY-MM-DD`. SVGs in `figures/`
come from the same Matplotlib function as the PNG, with transparent interaction
targets added at the original artist coordinates. `web/fingerprint.js` and
`web/fingerprint.css` are shared with the website under `assets/market/`.
The website keeps historical chart selection separate from its dated commentary.
Unavailable migrated Bitcoin values remain unavailable; no complete chart is
invented for those dates. The scheduled pipeline writes both PNG and SVG.

Launch the dashboard:

```bash
streamlit run app.py
```

## Automation and deployment

The primary scheduler in `automation/scheduler/` dispatches the existing
`.github/workflows/daily_market.yml` at 20:10 America/New_York, checks again at
20:15, and verifies readiness at 20:20. It rechecks at minutes 15, 20 and
25 of the next two hours, dispatching only missing work. It uses Cloudflare Workers Free and
GitHub's standard public-repository runners; no paid service is required.
The workflow's 02:15 UTC Tuesday–Saturday schedule remains a recovery fallback because
GitHub's native scheduled events can be delayed. See the
[scheduler setup and credential instructions](automation/scheduler/README.md).

The read-only `capture_opens.yml` workflow accumulates opening pairs for
one New York trading date. Scheduled times follow daylight saving time.
Cloudflare dispatches each daytime slot independently of GitHub cron.
These are retrieval times. Prices come from the instrument's daily bar,
not from a spot quote at the time the job starts.

| New York time | Collection |
| --- | --- |
| 08:45 | Nasdaq-100, gold and WTI futures, VIX, ten-year yield and dollar index |
| 09:45 | S&P 500 and Dow regular opens, plus any missing earlier pairs |
| 11:45 and 16:15 | Retry missing pairs only, ending before the evening rollover |
| 20:10 | Use verified pairs first, recover any gaps, sample Bitcoin and generate charts |

The S&P 500 and Dow compare the prior regular close (normally 16:00,
13:00 on an early close) with the 09:30 regular open. Overnight equity
quotes are excluded. Futures use their own dated daily bars, including a
valid weekday session on a cash-market holiday when supplied by the feed.

Each capture restores the same date's cache, preserves earlier valid pairs
and their capture times, and ignores out-of-window entries. No daytime
job writes history, renders charts or samples Bitcoin. Daytime and evening
attempts try both Yahoo hosts and multiple daily windows for missing pairs.
If a daily open is missing or overwritten, the collector requires a
verified prior daily close and matching 1-minute and 5-minute opens at the
exact session start. Sunday futures and dollar-index opens require a daily
observation. The collector skips an empty holiday or weekend placeholder
only when it can verify the previous trading date. A missing regular close,
partial holiday quote or conflicting session fails validation.

A zero futures open is unavailable, even when the feed has a live price
or a close. Each attempt checks all remaining instruments and reports the
missing symbols together. Partial evening results use a separate dated
cache so later retries can combine verified pairs as they arrive. An
incomplete attempt still fails and cannot commit a partial row or chart.
Additional GitHub recovery runs at 00:35 and 03:35 New York time Tuesday
through Saturday check the prior calendar day only, including on holidays.
They skip complete editions. Scheduled jobs can start late.

At 20:10 the automatic workflow saves a dated BTC quote before dependency
installation or fetching the other instruments. It keeps the first valid
observation through retries. The logged quote timestamp and UTC open date
identify the actual measurement window. A delayed native run and the next
morning's 06:15 and 10:15 New York checks can complete the prior calendar
day from that saved observation. They never use the new morning's spot
price. If the evening observation was never saved or is invalid, recovery
fails explicitly. Existing final rows remain untouched.

Regular NYSE holidays are listed
in the code without an external calendar dependency; rare unplanned closures
also fail visibly. Same-day observations collected before 20:10 New York time
are marked provisional. The evening primary or timely recovery refetches a
provisional row for that day and regenerates its PNG and SVG. The mirror waits
for the final snapshot. For other existing rows the pipeline uses the saved
values and repairs any missing figure.
Manual GitHub Actions runs accept an optional date for backfills. The commit
message names the resolved market date rather than the UTC commit date.

The PeidongGao repository is the canonical collector. The WillGaoLab mirror's
`mirror_market.yml` copies that date's row and exact PNG/SVG from a pinned
canonical commit instead of collecting prices independently. Existing
different historical mirror rows are not overwritten automatically. The CSV
schema, figure paths, Python pipeline and Streamlit app remain the same.

Collection after the close does not turn the eight opening gaps into closing
returns. Bitcoin's current price is sampled at collection time, so the new
20:10 Eastern collection falls on the following UTC date. Bitcoin measures
the move since that UTC midnight (normally 10 minutes in summer or 70 minutes
in winter at dispatch), using the actual fetch time.

For Streamlit Cloud, deploy this repository with `app.py` as the entry point;
the service installs `requirements.txt` automatically. The hosted dashboard
uses Google Analytics 4 and Microsoft Clarity to process usage and technical
analytics data under their respective terms and privacy policies.

## GitHub publishing checklist

Before the first push, initialize this directory as a Git repository (or clone
the intended repository into this location), add the GitHub remote, and review
the staged files. Do not commit `.venv/`, `.matplotlib/`, `__pycache__/`, the
local `demo/` prototype, or local Streamlit secrets; they are covered by
`.gitignore`.

After pushing the default branch, confirm that GitHub Actions is enabled and
that the repository or organization permits the workflow's `contents: write`
permission. The scheduled workflow commits only `data/history.csv` and
`figures/` when a new valid record is created. Use **Run workflow** with an
optional ISO date to backfill a missing trading day.

## License

This repository is released under the [MIT License](LICENSE). The license
applies only to the project's source code and documentation; it does not grant
rights to Yahoo Finance or exchange-provided data.

## Notes

Yahoo Finance daily bars are used for all indicators. For Bitcoin, only the
latest daily bar's open is used; its comparison price is the provider's current
market price. A manual backfill therefore records the BTC daily open and
current price available when the backfill runs, not historical prices for the
requested date.

The local `demo/` folder preserves the original prototype and manual example;
it is intentionally excluded from GitHub.

## Attribution

Daily Market Tracker is created and maintained by William (Peidong) Gao under
[WillGaoLab](https://github.com/WillGaoLab), an independent research and
learning brand for open-source tools and scientific workflows.

- Project website: <https://williampeidonggao.com>
- WillGaoLab: <https://github.com/WillGaoLab>
- Personal GitHub: <https://github.com/PeidongGao>
