# Phase 9.4.2 — Research Context Coverage Diagnostics + Hotfix

## Verdict

`DONE — CODE_READY_RESTART_REQUIRED`. The working production Monster was not
stopped, restarted or replaced. No financial replay was run.

## Root-cause evidence

At 2026-08-19 12:48 UTC the durable evidence contained 6,744 symbol snapshots
and no duplicate `(symbol, as_of)` groups. The collector had started at
05:21:51 UTC and was still running with zero collector errors and zero dropped
events.

| Component | Complete aggregate evidence | Classification | Root cause |
|---|---:|---|---|
| MTF 1h | 84 total, 7 per slowest symbol | EXPECTED_WARMUP + missing reuse | Gate requires 20 complete candles; existing 1m history was not seeded. |
| MTF 4h | 12 total, 1 per symbol | EXPECTED_WARMUP + missing reuse | Gate requires 20 complete candles (80 hours naturally). |
| MTF 1d | 0 | EXPECTED_WARMUP + missing reuse | Gate requires 20 complete candles (20 days naturally). |
| Relative Strength | 0 usable | EXPECTED_WARMUP, secondary | Requires asset/BTC/ETH/equal-weight returns for all 15m/1h/4h/1d windows. |
| Stablecoins | 876 usable symbol-minutes | BUG / source degradation | Poller ran; repeated Coinbase timeouts removed the USDT USD anchor and the available Binance cross was not used for reconstruction. |

The gate is 20 candles (`sma_short`), not 50. SMA50/EMA50 availability therefore
does not create a false 50-candle gate. Partial aggregate records with gaps were
reported separately (36 at 1h and 24 at 4h at the audit time); no aggregate was
rejected as stale or due to an as-of mismatch.

## Changes

- safe bounded historical 1m warmup for future snapshots only;
- exact `BACKFILLED`/`RECONSTRUCTED` provenance propagation;
- RS reason codes and complete dependency validation;
- stablecoin cross reconstruction and provider clock-skew handling;
- actual stablecoin source/time diagnostics in the research envelope;
- canonical CLI/API window validation and bounded-window denominator fix;
- indexed snapshot status summary;
- read-only diagnostics API/CLI and strategy-specific readiness;
- explicit rolling-60-second counter semantics.

No migration, financial configuration, baseline, Phase 8.6, Decision, Scanner,
Risk, Paper, private API, LLM or GPU behavior changed.

## Observed coverage after reporting fix

For `last_6h`, the corrected denominator was 4,332 symbol-minutes (361 inclusive
collector-live minute marks × 12), actual snapshots 4,320 and missing snapshots
12. Joint full coverage remained 0 because the long MTF/RS requirements were
genuinely unavailable. `CROWDING_FILTER` was 4,311 / 4,332 = 99.5152% in that
window; over all evidence it was 6,580 / 6,996 = 94.0537%. This profile does not
require long MTF, RS, leadership or stablecoins, so the result is internally
consistent.

The earlier value `snapshots_last_minute=24` was two 12-symbol minute batches
inside the same rolling 60-second interval. It was not a durable duplicate.

## Activation and resource impact

The current process cannot load changed Python without a restart, so production
continues safely on the previous code. At the next normal restart, one background
worker reads at most 21 days of 1m candles one symbol at a time and aggregates
them in a single pass. Peak memory is bounded to one symbol's history plus 60
aggregates per symbol/timeframe. Subsequent starts skip already warm histories.

## Verification

- Phase 9.4.2 regression cases: 28 passed;
- full suite: 920 passed;
- `python -m compileall -q src tests`: passed;
- Alembic: unchanged at `20260818_0023`; no migration created or applied;
- CLI `research-coverage --window last_6h`: passed;
- CLI `research-overlap --window last_6h`: passed;
- CLI `research-diagnostics`: passed through the read-only PostgreSQL fallback
  because the running process intentionally still serves the pre-hotfix routes.

Production PID was 7152 before and after. Runtime remained `LIVE`, `/ready=true`,
database and Binance remained healthy, Bybit remained connected but degraded by
its existing continuity/REST warning, and `new_risk_allowed=true`. Decision was
`ACTIVE` at 12.0 evaluations/minute. The research collector remained running
with zero errors and zero dropped events. Phase 8.6 remained `COLLECTING`, N=3.
The baseline fingerprint remained
`656b663e53a9dfa4041606648434aab1133168b0d83604cda0040cd229091445` and
the financial fingerprint remained
`a414e48889bcedb869566a997ce6e7843756852959fdcc706345757c55b4d59d`.

## Legal change check

Official Russian sources were checked on 2026-08-19 and recorded in
`docs/LEGAL_RU.md`. The phase remains internal research/Paper-only and changes no
user recommendation, execution, custody, money, subscription or public-product
boundary. `LEGAL_REVIEW_REQUIRED=NO`; this is not a compliance certification.
