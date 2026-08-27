# Phase 9.0A.3 — Decision Funnel + Experiment Watchdog report

## Verdict

DONE. The diagnostics-only layer is implemented and the real local Phase 8.6
experiment was investigated without changing financial behavior.

## Real root cause

The active forward account is `default`. PostgreSQL contains zero
`decision_audits` rows for that account, while other isolated replay accounts
contain extensive historical Decision audits (the largest has 518,400 rows).
Production lifespan wiring creates Feature and Scanner services and the Forward
fill collector, but does not construct or schedule a periodic live
`DecisionExecutionService` coordinator. `/scanner` is evaluated only when its GET
endpoint is requested.

Therefore N=0 is technically suspicious: it is not evidence that `baseline-v1`
continuously rejected market conditions. There were no live baseline evaluations,
so there are also no genuine rejection reasons or near misses to report.

## Implementation

- GET-only `/operator/funnel` and `/operator/watchdog` endpoints;
- `monster funnel` and `monster watchdog`, including `--json` and four windows;
- indexed scalar-only SQL projection over existing Decision/Forward evidence;
- deterministic existing-reason counters and per-symbol breakdown;
- diagnostics-only 4/6 confirmation near miss for the existing 5/6 baseline;
- documented liveness verdicts and temporal outcome cutoff;
- PostgreSQL fallback for `funnel` when an older/offline runtime lacks the route;
- no table, migration, feature-payload persistence, model call, or financial hook.

## Real validation on 2026-08-14

- Runtime: `LIVE`; reconciliation `CONSISTENT`; catch-up `COMPLETE`.
- `/ready`: true with only non-blocking stale raw-trade warnings; candles/features
  fresh for all 12 symbols and no critical gaps.
- 6h and 24h: Decision evaluations 0, scanner candidates 0, near misses 0,
  OPEN_LONG 0, Risk 0, Paper opened 0, Forward enrolled 0, completed 0.
- Watchdog: `PIPELINE_STALLED`, `DECISION_RUNTIME_NOT_WIRED`.
- Phase 8.6 remained `COLLECTING`, N=0.
- Experiment fingerprint remained
  `bc57bb214150cd7a5718ebe907150fe12e32eb606501bfbe669b42231ff89021`.
- Baseline fingerprint remained
  `656b663e53a9dfa4041606648434aab1133168b0d83604cda0040cd229091445`.
- Financial config fingerprint remained
  `a414e48889bcedb869566a997ce6e7843756852959fdcc706345757c55b4d59d`.

The stopped PostgreSQL container caused an unclean runtime recovery. Normal
market-only Phase 7.6 recovery fetched 53,532 missing Binance/Bybit candle rows and
created zero phantom trades. This was not a trading replay.

## External Intelligence and Regime side check

The earlier degraded External Intelligence snapshot was operational staleness
after the prior runtime stopped, plus per-process counters that started at zero;
it was not a disabled registry. Durable PostgreSQL already contained healthy
source history. After normal runtime startup all three configured sources were
healthy/current with 199 documents. No configuration or financial behavior was
changed.

`regime_shock_shadow.enabled=false` was not the current configured architecture.
The current code/config creates the service in shadow mode; real `/ready` reports
enabled=true, shadow=true, affects-readiness=false, and durable observations are
present. The earlier response came from a stale/older runtime state rather than a
financial policy change.

## Tests and resources

- 612 tests passed in 29.9 seconds on the final run.
- `compileall` passed.
- Alembic `20260812_0020 (head)`; `alembic check` found no operations.
- Five live calls averaged about 148 ms for funnel and 832 ms for watchdog. The
  watchdog intentionally performs fresh readiness/feature checks across 12 symbols.
- Persistent telemetry storage: 0 bytes/day.
- Observed Windows process peak working set: about 147 MiB.
- Agent/model provider: disabled; external model calls 0; cost 0; GPU unused.

Phase 9.0B, tuning, Population/Evolution, LLM integration, and a live Decision
coordinator remain unimplemented. Adding the coordinator would activate financial
behavior and requires a separately approved phase after deciding how to protect
the sealed Phase 8.6 cohort.
