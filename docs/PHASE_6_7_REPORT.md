# Phase 6.7 verification report

Date: 2026-08-10. Alembic remained at `20260810_0009`; Phase 6.7 required no
new table because manifest/cursor fields fit the existing checkpoint JSON.

## Delivered architecture

`HistoricalReplaySource` has two delivery modes behind one
`ReplayMarketDataset` contract:

- `MATERIALIZED`: the unchanged small/reference path;
- `STREAMING_SQL`: the default CLI research path.

The streaming source creates a deterministic manifest with configured symbol
order, requested/warmup range, counts, available first/last identities, missing
ranges, per-symbol fixed-chunk hashes, aggregate dataset SHA-256 and manifest
SHA-256. Dataset SHA-256 incrementally hashes the normalized semantic candle
fields in symbol-major legacy order. It does not use database IDs and remains
exactly equal to the materialized fingerprint.

At runtime one multi-symbol SQL query loads each fixed 240-minute chunk ordered
by time, configured symbol order and source. `SimulationClock` is the only clock.
Each step filters to `close_time <= as_of`; Feature/Scanner never receive a
future candle. The rolling buffer retains the 500-candle warmup plus boundary
chunks and releases older tuples. A four-entry immutable LRU provides bounded
short-population reuse; no full-period cache exists.

Every loaded chunk is checked against the fixed manifest. A final bounded
manifest rescan catches mutation of an already processed chunk. Mutation is a
persistent critical integrity violation. Checkpoints now contain the manifest
fingerprint and source cursor. Resume re-reads and validates the warmup window,
then requires the reconstructed cursor to match the signed checkpoint.

## Backfill

Public, keyless Binance backfill is sequential. Complete stored pages are
recognized on resume; incomplete pages are fetched, normalized, and committed
immediately with one atomic batch upsert. Page size is at most 1000 candles and
progress is emitted as JSON.

The common range `2026-07-08 15:40 UTC` through `2026-08-08 00:00 UTC` was
backfilled for all 12 configured symbols. The first tool window stopped safely
after 124 seconds; resume completed from stored pages in 767.2 seconds. Each
symbol has exactly 43,700 covered candles for this range and manifest readiness
is true. BTC retained its wider 55,220-candle local history.

## Real source memory scaling

Read-only PostgreSQL benchmarks used one process per row, 240-minute chunks,
500-candle warmup and active Resource Governor.

| Universe | Period | Dataset candles | Peak/final RSS MiB | Peak/final buffered rows | Runtime s |
|---|---:|---:|---:|---:|---:|
| BTC | 1d | 1,940 | 73.84 / 73.84 | 960 / 500 | 0.35 |
| BTC | 7d | 10,580 | 75.10 / 75.10 | 960 / 500 | 1.56 |
| BTC | 30d | 43,700 | 80.82 / 80.82 | 960 / 500 | 6.75 |
| 12 symbols | 7d | 126,960 | 109.26 / 109.26 | 11,520 / 6,000 | 14.38 |
| 12 symbols | 30d | 524,400 | 115.71 / 115.71 | 11,520 / 6,000 | 62.24 |

BTC 30d has 22.5 times the input candles of 1d but only 1.095 times the measured
RSS. The 12-symbol 7d and 30d runs have exactly the same buffered-row peak.
Manifest metadata grows with chunk count, but candle-object working memory does
not grow with the full period.

90d was not run: local history has only about 38 days for BTC and 30d+500m for
the full universe. Per the safety contract, 12-symbol/90d was not backfilled or
attempted before a safe full 12-symbol/30d experiment.

## Full 12-symbol baseline observation

A synchronized 12-symbol/1d `STREAMING_SQL` Experiment completed successfully:

- experiment: `87f44794-d93c-57e4-9190-588d7b8a5b9a`;
- period: `2026-08-07 00:00 UTC` to `2026-08-08 00:00 UTC`;
- 1,440 market steps / 17,280 symbol decisions;
- wall time 421.7 seconds; peak RSS 340.71 MiB;
- integrity `VALID`; result fingerprint
  `7fef0c858bdffc4e55cdf86d95e29465ad368cc1bbb356dc00288085c585356a`;
- one closed ADA/USDT trade; total net PnL `-0.846910268196409769 RUB`;
- ending equity `999.153089731803590231 RUB`;
- max drawdown `0.0895969%`; exposure `4.02778%`;
- average/median holding time 58 minutes;
- valid open setups 1;
- Risk approved/reduced/rejected: 2 / 0 / 0;
- equal-weight buy-and-hold: `-1.8882536081325469303008129 RUB`;
- no-trade control: `0 RUB`.

Main gate blockers were scanner (17,249), momentum (17,085), insufficient
confirmations (17,037), trend (15,901), volume (12,508), RSI (10,226), and
structure (9,141). This is observation only; `baseline-v1` was not tuned.

Full 12-symbol/7d and 30d experiments were not forced. Conservative persistent
decision-audit estimates are 945 MiB and 3.96 GiB, above the configured 256 MiB
output guard. Streaming market working-set estimate is period-independent at
about 272.8 MiB, so the remaining blocker is durable audit volume, not candle
RAM. Linear runtime projections from the 1d run are approximately 49 minutes
and 3.5 hours. A 90d audit estimate is 11.87 GiB and ~10.5 hours, in addition to
missing history.

## Storage growth

After backfill and the 1d experiment:

- OHLCV: 21.79 -> 171.44 MiB (`+149.65 MiB`);
- decision audit: 373.41 -> 430.74 MiB (`+57.34 MiB` for 17,280 decisions);
- paper transactions: 0.125 MiB physical relation size;
- experiment metadata: about 0.180 MiB;
- active progress/checkpoints: about 0.281 MiB.

Decision audit remains complete and persistent; reporting does not materialize
it in Python.

The per-symbol value reconstructed from `NUMERIC(38,18)` position rows differs
from the higher-precision in-memory aggregate by `3e-18 RUB`. The immutable run
metric/result fingerprint retains the original Decimal value; this pre-existing
storage-scale rounding is economically immaterial but should remain documented.

## Verification

`202 passed in 3.92s`; `compileall` passed for `src`, `scripts`, and `tests`.
Coverage includes materialized/streaming feature, scanner, decision, fill,
metric, control, gate and result equivalence; canonical SQL order; bounded
buffers and release; no-look-ahead at chunk boundaries; cross-chunk gaps;
manifest determinism and tampering; mutation during run; multi-symbol clock;
resumable/idempotent backfill; shared short-population chunk reads; source cursor
checkpoints across chunk boundaries; forged cursors; and period-independent
streaming preflight.

## Remaining limitations and recommendation

The market source meets the Phase 6.7 bounded-streaming objective. The full
12-symbol/30d Definition-of-Done benchmark remains intentionally blocked by the
audit output policy, not source RAM. Before Phase 6.75, decide and document a
safe persistent-audit storage/retention budget or a partitioned archival policy;
do not weaken audit completeness silently. Also obtain and validate 90d history
only after the 30d full experiment becomes safe.

No Phase 6.75 work was started. No baseline, Risk, Decision, or historical
execution rule changed. No private/signed exchange API, key, real order,
withdrawal, futures, leverage, short, other exchange, LLM/agent, or evolution
capability was added.
