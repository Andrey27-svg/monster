# Phase 9.0A.5 forward coverage integrity

This phase is read-only observability over the active Phase 8.6 experiment. It
does not change baseline-v1, Scanner, Decision, Risk, Paper, execution,
eligibility, enrollment, temporal-integrity-v1 or any financial fingerprint.

## Durable evidence

The projection reads only existing records:

- `runtime_sessions` for bounded process evidence. A clean session ends at
  `ended_at`; an unfinished/unclean session ends at its last durable heartbeat.
- append-only `runtime_transition_events` for exact state intervals;
- immutable `decision_audits` for per-minute, per-symbol evaluations;
- `market_provenance_ranges` for `BACKFILLED` and `RECONSTRUCTED` ranges;
- immutable forward experiment/enrollment/result records for N/open counts.

No uptime is extended beyond a durable timestamp. Gaps between evidenced
sessions are offline. Missing transitions inside an evidenced session are
reported as unknown, not silently assigned to LIVE. `BACKFILLING`,
`CATCHING_UP`, recovery states and `DEGRADED` are never LIVE.

## Formulas

`LIVE coverage = durable LIVE seconds / calendar seconds in the selected window`.

An expected decision cycle is a full UTC minute wholly contained in a durable
LIVE interval. Its denominator is `expected cycles * frozen universe size` (12
for the active experiment). The numerator is the number of unique immutable
`(minute, symbol)` Decision evaluations in those expected cycles:

`Decision coverage = observed unique evaluations / expected evaluations`.

Offline minutes never enter that denominator. A cycle with some but not all
symbols is partial; any incomplete cycle is also a missed complete live cycle.
No historical decision or trade is created.

Historical `/ready` values were not persisted as an independent time series.
Therefore `financial_ready_seconds` is deliberately a conservative lower bound:
only complete 12-symbol Decision cycles inside durable LIVE minutes are counted.
It must not be interpreted as exact second-level historical readiness.

## Provenance

- `LIVE_OBSERVED` is proven by immutable Decision audits produced only by the
  post-persistence live closed-candle trigger.
- `BACKFILLED` and `RECONSTRUCTED` come from the existing provenance range model.

Backfill counts remain visible but never increase LIVE or decision coverage.

## Time distribution and quality

The report exposes UTC hours 00-23, four six-hour groups and weekday/weekend
coverage. Each percentage is LIVE seconds divided by calendar seconds belonging
to that bucket.

Coverage-only quality is deterministic:

- `INSUFFICIENT`: runtime or decision denominator is unavailable;
- `LIMITED`: LIVE below 25%, fewer than 8 observed UTC hours, or Decision below 90%;
- `MODERATE`: LIVE below 75%, fewer than 20 observed UTC hours, or Decision below 99%;
- `BROAD`: all broader thresholds are met.

These labels are not financial conclusions and do not evaluate performance.

## Interfaces

```powershell
.\monster.cmd coverage
.\monster.cmd coverage --json
.\monster.cmd coverage --window current
.\monster.cmd coverage --window 24h
.\monster.cmd coverage --window 7d
.\monster.cmd coverage --window all
```

The API is `GET /operator/coverage?window=all`. During a rolling deployment,
when the already-running older process does not yet expose the endpoint, the CLI
uses the same read-only projection directly against PostgreSQL. It never starts
or restarts Monster.
