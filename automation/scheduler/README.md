# Daily scheduler

On trading days the Worker also dispatches the read-only capture workflow
at 08:45, 09:45, 11:45 and 16:15 New York time. GitHub cron remains an
independent fallback. Both use the same date-specific cache and concurrency
group. An active capture suppresses the duplicate dispatch.

This scheduled-only Cloudflare Worker starts the existing GitHub Actions
Python pipeline at 20:10 America/New_York on U.S. trading days, checks again
at 20:15, and verifies the result at 20:20. A recovery attempt is made
when the deadline is missed; a failed scheduled invocation is logged rather
than reporting success. An already-running job is not dispatched twice.

At minutes 15, 20 and 25 of both 21:00 and 22:00 New York time the Worker repeats the same
source, mirror and verification checks independently of GitHub cron delays.
Complete days require no writes. The native GitHub schedules remain enabled.
The next calendar morning, 06:15/20/25 and 10:15/20/25 New York checks
target yesterday, including Friday on Saturday. A delayed native run can
also recover yesterday. For an incomplete session the automatic pipeline
requires the BTC quote saved on that session's evening and rejects a missing
or mismatched observation. Completed sessions need no new price. The mirror
copies only from the exact completed source revision.

Cloudflare cron expressions use UTC and cover both possible Eastern
offsets. The handler accepts only the correct New York
hour and rejects stale invocations. Its holiday policy is checked against the
Python collector across 2020–2035 in the test suite. Half days retain the
20:20 readiness target. Unexpected exchange closures remain visible failures,
matching the existing pipeline.

The Worker creates no HTTP route, database, queue or storage binding. It uses four UTC cron expressions. Standard Ubuntu Actions runners
remain free because both repositories are public. No paid plan is required;
do not upgrade a Cloudflare subscription for this component. Shared account
quotas and provider availability still apply; this is not a guaranteed deadline.

## Authentication and deployment

Use a dedicated GitHub credential, not an existing personal CLI login token.
It must be able to read contents and dispatch Actions in both
`PeidongGao/Daily_Market_Tracker` and `WillGaoLab/Daily_Market_Tracker`.
Because these are owned by different personal accounts, a dedicated classic
PAT with only `public_repo` scope is one option. Its access covers the public
repositories the issuing account can write; it does not grant private-repository
access. An expiring token requires rotation before expiry. Alternatively use
separate suitably scoped credentials as `SOURCE_GITHUB_TOKEN` and
`MIRROR_GITHUB_TOKEN`. GitHub Apps can also provide these permissions.

Never paste credentials into chat, commit them, put them in configuration, or
reuse the human `gh` OAuth token in the Worker. Enter the dedicated token in
Wrangler's secure prompt:

```sh
cd automation/scheduler
npm ci --ignore-scripts
npm test
npm run test:runtime
npm run check
npx wrangler secret put GITHUB_TOKEN
npm run deploy
```

Only a successful dispatch is not completion: each tick checks an exact
canonical commit, the target CSV row and both figure blobs. Once the source
is complete, the mirror workflow is dispatched with that exact source commit.
Completion requires the mirror's target row and PNG/SVG Git blob hashes to
match the source. Existing different historical rows fail visibly and are
never overwritten; only future new dates automatically converge.

Same-day collections started before 20:10 New York time carry the source label
`Yahoo Finance (provisional)`. The Worker requests an evening snapshot even if
that row and both figures already exist. The primary or recovery run uses the saved evening BTC observation
and regenerates the PNG and SVG. The mirror waits for the final canonical commit. Manual retries and
historical backfills retain their existing-row behavior. Older rows have no
collection-time marker and remain untouched.

For this change, merge the canonical workflow and collector first, then deploy
the matching Worker from the merged commit with the existing scheduler secrets.
The mirror workflow runs the sync script from the pinned canonical checkout.

The native source schedule remains a secondary recovery path. The mirror
uses `mirror_market.yml` to copy the canonical outputs with its own built-in
`GITHUB_TOKEN`; no cross-repository publishing credential is needed in Actions.
The old independent mirror collector is manual-only.

## Read-only smoke checks

An existing canonical date can test source dispatch without changing its row:

```sh
gh workflow run daily_market.yml --repo PeidongGao/Daily_Market_Tracker \
  --ref main -f date=2026-11-04
gh workflow run mirror_market.yml --repo WillGaoLab/Daily_Market_Tracker \
  --ref main -f date=2026-11-04 -f verify_only=true
```

Use the latest fully present canonical date for future tests. Do not replay a
conflicting historical date into the mirror without a separately reviewed data
correction. Logs contain outcome/date/commit identifiers, not tokens or response
bodies. Use the Cloudflare dashboard's scheduled invocation status to inspect
deadline failures; this component does not send email or other messages.

## Runtime regression coverage

The scheduler uses `redirect: "manual"` and rejects non-2xx responses, including
redirects, without following them or forwarding credentials. Cloudflare workerd
does not support `redirect: "error"`; Node-only mocks previously missed this
runtime failure. CI now also runs the native workerd fetch path with intercepted
GitHub responses, covering successful dispatch and rejection of redirects.
