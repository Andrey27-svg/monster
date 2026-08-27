# Phase 6.6 verification report

Date: 2026-08-10. Baseline: `baseline-v1` unchanged. Historical execution:
unchanged deterministic candle approximation.

## Implemented architecture

- `experiment/streaming.py`: incremental financial and gate accumulators. The
  runner no longer materializes complete decision, fill, or equity histories for
  reporting. PostgreSQL decision audit remains complete.
- `experiment_run_progress` / migration `20260810_0009`: compact active state,
  resource observations, and fingerprinted mid-run checkpoints.
- Stable per-run replay identity plus existing account-scoped Decision, Thesis,
  Risk, Paper, Position, and Fill persistence. Resume restores clock and
  accumulators and verifies the durable financial state before continuing.
- `replay/cache.py`: frozen `ReplayStep` LRU shared only for market-derived
  Feature/Scanner results. Strict entry bound and cache telemetry.
- Dialect-native PostgreSQL/SQLite candle `ON CONFLICT DO UPDATE`; closed candles
  cannot reopen.
- Resource Governor soft RSS/CPU observations, adaptive delay, hard checkpoint/
  pause, disk and estimated replay-dataset memory preflight.
- Compact `inspect_experiment.py --progress-only`, safe benchmark comparison,
  storage inspection, and atomic-upsert smoke diagnostics.
- Legacy Phase 6.5 immutable experiment IDs remain readable after adding new
  resource-policy fields.

## Determinism and resume

Fixed-data tests prove exact equality between streaming and materialized metrics,
including Decimal aggregation order. Cache enabled/disabled population runs have
the same semantic result fingerprint. Pause/restart/resume has the same decision
sequence, ending equity, metrics, gates, and result fingerprint as an uninterrupted
run; repeating resume does not add decisions or fills. Forged checkpoints are
rejected with persistent `checkpoint_tampering` integrity events.

Real PostgreSQL restart smoke:

- experiment `d0e7da39-36e9-5c30-a3d7-fcd5213c8e15`;
- first process paused at step 10/120 (`2026-07-02T02:10:00Z`);
- a separate process read the checkpoint and resumed to 120/120;
- final state `COMPLETED`, integrity `VALID`, 120 decisions.

## Safe shared-computation benchmark

Short fixed dataset, one process, one worker, guards enabled:

| Members | Mode | Runtime s | Peak RSS MiB | Feature / scanner calculations | Hit ratio |
|---:|---|---:|---:|---:|---:|
| 1 | non-shared | 0.0210 | 40.02 | 6 / 6 | 0% |
| 1 | shared | 0.0117 | 40.16 | 6 / 6 | 0% |
| 10 | non-shared | 0.1051 | 42.58 | 60 / 60 | 0% |
| 10 | shared | 0.0688 | 42.98 | 6 / 6 | 90% |
| 50 | non-shared | 0.5482 | 54.62 | 300 / 300 | 0% |
| 50 | shared | 0.3262 | 57.16 | 6 / 6 | 98% |

Shared and non-shared fingerprints matched for every population size. At 50
members runtime improved by about 40.5%; cache cost was about 13 KiB on this six-
step dataset. Logical output size did not shrink because complete audit is an
intentional invariant.

## SQL-backed memory benchmark

One BTC/USDT member, PostgreSQL audit, one worker, cache max 4096:

| Period | Candles / decisions | Runtime s | Peak/final RSS MiB | Cache peak | Evictions |
|---:|---:|---:|---:|---:|---:|
| 1d | 1,440 | 35.7 | 120.8 | 1,440 | 0 |
| 7d | 10,080 | 264.5 | 256.5 | 4,096 | 5,984 |
| 30d | 43,200 | 1,374.8 | 593.8 | 4,096 | 39,104 |

The prior Phase 6.5 30d run used 1,573.9 MiB and 1,639.3 seconds. Phase 6.6 used
62.3% less peak RSS and 16.1% less runtime on the same market period. Both paths
produced the same decision-sequence fingerprint
`ac801869322a43745f...ee0fa`, the same financial metrics (4 trades, net PnL
-0.9117461963 RUB, max drawdown 0.111172%), and the same gate counts after
preserving the Phase 6.5 `scanner_gate_failed` vocabulary.

Cache memory plateaus at 4096 entries (~8.6 MiB). Total process RSS still grows
with period length because `RepositoryHistoricalMarketDataSource` materializes
the immutable input candles for the whole period. It no longer grows from
retained decision/equity reporting objects during the run, but the input dataset
is not yet a rolling/lazy store.

## PostgreSQL observations

After verification runs:

- `ohlcv_candles`: 62,785 rows, 22,847,488 physical bytes;
- `decision_audits`: 114,300 rows, 391,544,832 physical bytes (~3.35 KiB/row);
- `paper_transactions`: 35 rows, 131,072 bytes;
- `experiment_runs`: 8 rows, 188,416 bytes;
- `experiment_metrics`: 8 rows, 81,920 bytes;
- `experiment_run_progress`: 5 rows, 294,912 bytes, 196 checkpoints written;
- free local disk after runs: ~51.3 GB.

Audit rate is one decision row per symbol/member/minute: 1,440 rows per day. No
retention or deletion was added. A future policy can partition/archive completed
audit by experiment and time, but must retain immutable fingerprints and a
verifiable manifest.

Real PostgreSQL concurrent upsert smoke ran two tasks against the same candle
identity. Both completed, exactly one row remained, and a later forming update
did not reopen the closed candle.

## 12-symbol and 90-day readiness decision

The full 12-symbol 30d run was **not started** because the new preflight rejected
it before loading/backfilling data:

- 518,400 candles/decisions;
- conservative dataset working-set estimate: 6,145.3 MiB vs 2,048 MiB hard RSS;
- conservative audit estimate: 3.96 GiB (measured projection ~1.65 GiB);
- runtime projection from the real one-symbol run: ~4.58 hours;
- eleven symbols do not currently have 30 days of imported REST history.

The 12-symbol 90d case is also unsafe and was not started:

- 1,555,200 candles/decisions;
- dataset estimate: 18,295.3 MiB;
- conservative audit: 11.87 GiB (measured projection ~4.96 GiB);
- runtime projection: ~13.75 hours.

The safest current batch is a **time partition containing all 12 symbols**, not a
symbol split, because symbol splitting changes portfolio Risk/exposure semantics.
Start with 12 symbols × 1–2 days, validate actual RSS/runtime, then advance through
non-overlapping periods. This resets account state at period boundaries and is
therefore an evaluation batch, not a bit-for-bit substitute for one continuous
30d portfolio run.

## Remaining limitation / Phase 6.75 recommendation (not implemented)

For a continuous 12-symbol 30–90d portfolio run, replace the fully materialized
`ReplayDataset` candle objects with an immutable rolling/columnar historical
window (or a bounded SQL cursor plus deterministic prefetch) while retaining the
same dataset fingerprint and `close_time <= as_of` contract. Benchmark batched
audit inserts or PostgreSQL COPY-compatible persistence only if transaction and
idempotency semantics remain exact. Consider time partitioning/archive for old
decision audit, never automatic deletion. No Phase 6.75 code was started.

## Safety boundary

No private exchange API, key/secret, real order, withdrawal, futures, leverage,
short, LLM, agent, mutation/crossover, or automatic evolution capability was
added.

## Final verification

- `python -m compileall -q src scripts tests`: passed;
- full `pytest`: 187 passed;
- Alembic current/head: `20260810_0009`;
- old Phase 6.5 experiment `ae568314-9d19-5845-8d3c-366ddc6dbc25`
  opens successfully under the compatibility validator;
- PostgreSQL completed-progress inspection works in a fresh process without
  reading decision audit rows.
