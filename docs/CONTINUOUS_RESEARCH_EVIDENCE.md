# Continuous Research Evidence (Phase 9.4.1)

## Why this exists

Phase 9.4 could not run a defensible primary financial replay because the overlap where Spot, derivatives, multi-timeframe context, breadth, relative strength and stablecoin evidence were all known at the same point in time was `0 / 2,879` minutes. Phase 9.4.1 creates that history prospectively. It is research evidence, not a signal and not an input to Scanner, Decision, Risk, Paper or Phase 8.6.

## Chosen architecture and safety

The collector is a bounded background task in the normal Monster process. It subscribes to the existing `MarketObserver.subscribe_closed_candles()` channel, so it does not create a second Spot WebSocket. Its own queue is bounded to 64 candles and uses non-blocking writes; overflow creates a research gap instead of applying backpressure to the financial path. It starts only after the runtime is `LIVE` and uses the existing PostgreSQL pool.

Derivatives are sampled with unsigned public REST only every 300 seconds: four bulk requests plus one Binance current-OI request per configured symbol (16 requests/cycle for 12 symbols). Stablecoins use three unsigned public GETs every 60 seconds. Concurrency remains bounded by the existing provider semaphore (two maximum); the collector itself has one consumer. No private API, signed request, order method, LLM or GPU exists in this branch.

This was selected over a second process because a second process would need another Spot connection or an inter-process bus and could accidentally duplicate expensive streams. It was selected over periodic database-only reconstruction because only consumption of the already-live closed-candle event can truthfully preserve `LIVE_OBSERVED` knowledge.

The current production process is not hot-patched. Code activation requires the next normal user restart: `CODE_READY_RESTART_REQUIRED`.

## Contracts and cadence

`ResearchEvidenceSnapshot` is immutable and contains stable `snapshot_id`, `as_of`, `recorded_at`, symbol, shared `market_snapshot_id`, component envelopes, coverage/quality flags, provenance breakdown, component fingerprints and final fingerprint. `ResearchMarketSnapshot` stores breadth and stablecoin state once per minute; 12 symbol rows reference it rather than copying it.

Cadence:

- symbol snapshot: once per closed 1m candle batch, nominally 1/minute/symbol;
- derivatives current sample: 5 minutes;
- stablecoin sample: 1 minute;
- 5m/15m/1h/4h/1d aggregates: only after the exact boundary closes;
- snapshot builder/policy/threshold versions: `continuous-research-evidence-*-v1`.

The existing derivatives thresholds apply, including point-in-time stale checks. Stablecoins are stale after 300 seconds. Collector liveness becomes degraded after 180 seconds without a snapshot once collection has started. A component marked stale or quality-invalid counts as missing; it is never replaced by artificial `NEUTRAL`.

## Point-in-time and provenance policy

Every component has `evidence_available_at` and `observed_at`. Both must be at or before snapshot `as_of`; future evidence is rejected and named in `quality_flags`. Forming higher-timeframe candles never enter the complete aggregate history. A higher-timeframe candle is `COMPLETE` only with every distinct closed 1m minute in its bucket.

Provenance is explicit:

- `LIVE_OBSERVED`: Monster actually received it while the collector was live;
- `BACKFILLED`: an exchange/API history was fetched later;
- `RECONSTRUCTED`: a derived value was calculated later or combines provenance.

All-live components produce `LIVE_RESEARCH_EVIDENCE`; any mixed, backfilled or reconstructed snapshot is `HISTORICAL_RESEARCH_EVIDENCE`. Backfilled data is never relabelled live. Phase 9.4.1 does not add liquidation history or a new liquidation WebSocket.

A deterministic context calculated at the live boundary from exclusively live-observed inputs remains `LIVE_OBSERVED`: Monster could actually know it then. `RECONSTRUCTED` is reserved for a calculation performed later or for mixed/unknown input provenance.

## Storage and idempotency

Migration `20260818_0022` adds only:

- `research_timeframe_candles`;
- `research_market_snapshots`;
- `research_symbol_snapshots`;
- `research_collector_events`.

All four are append-only through PostgreSQL immutable triggers. Stable semantic fingerprints and primary identities make retries idempotent. An identical retry is a no-op; a conflicting payload for the same identity fails closed. Corrections require a new version/fingerprint, never an update/delete. Existing raw trades, OHLCV, financial tables and runtime history are untouched.

Migration `20260818_0023` adds only three compact coverage projection columns to the newly created `research_symbol_snapshots` table, so operator windows do not decompress full payloads. The active 0021 runtime can reconcile directly to 0023 through an explicit composite research-only compatibility manifest; unknown transitions still fail closed.

At 17,280 symbol rows/day, the contract pilot measured 5,959 uncompressed and 1,374 zlib-compressed bytes per synthetic symbol snapshot. Real compact contexts are larger, so the operating estimate is deliberately conservative: 70–150 MB/day including market rows and indexes, or about 2.1–4.5 GB per 30 days. Payloads use deterministic `zlib-6`; query keys remain indexed columns. Retention/archival is intentionally not implemented: deletion would violate the current append-only evidence policy. A later explicit archival phase should partition/archive by month after measuring real `pg_total_relation_size`.

## Coverage and joint overlap

Coverage windows are current session, 6h, 24h, 7d and all collected. The exact denominator is:

> configured symbol-minute opportunities while the research collector was LIVE.

It is not the number of minutes in all exchange history. Expected snapshots equal live collector minutes × 12 configured symbols. The tracker reports actual, complete, partial, insufficient, missing, live-observed, backfilled and reconstructed counts plus per-component counts.

`JOINT EVALUABLE COVERAGE` is complete symbol snapshots divided by that expected denominator. It also reports first/last complete timestamp, the longest consecutive minute window where all 12 symbols were complete, and missing-component counts.

Requirement profiles are versioned and fail closed:

- `FULL_MONSTER_RESEARCH`: all Spot, five MTF, breadth, RS, leadership, funding, OI, basis and stablecoins;
- `LEVERAGE_BUILDUP`: Spot + OI + funding + basis + 1h/4h + breadth;
- `PULLBACK_RISK_ON`: Spot + 5m/15m/1h/4h + breadth + RS;
- `CROWDING_FILTER`: Spot + funding + OI + basis + breadth;
- `DELEVERAGING`: Spot + OI + funding + 15m/1h + breadth;
- `BROAD_PARTICIPATION`: Spot + 1h/4h + breadth + RS + leadership;
- `RELATIVE_STRENGTH_DERIVATIVES`: Spot + OI + funding + basis + 1h + RS.

## Restart, failure isolation and health

On shutdown, completed aggregates and snapshots remain durable. On restart, up to 60 completed aggregates per symbol/timeframe are restored. Offline minutes are not counted as collector-live minutes and are not reconstructed as live knowledge. Existing Spot backfill remains independent. Phase 9.4.1 performs no automatic heavy derivatives backfill; missing non-reconstructable evidence remains partial.

Collector health is independently `STARTING`, `ACTIVE`, `PARTIAL`, `DEGRADED`, `STOPPED` or `ERROR`, with running/start/last snapshot/last complete/counts/errors/pending/latency/drop metrics. It never changes `/ready`, financial readiness or `new_risk_allowed`. Provider, calculation and research DB failures are caught/audited inside the branch. Main observer, Decision and forward collection continue.

Read-only visibility:

- `GET /operator/research-evidence` / `monster.cmd research-evidence`;
- `GET /operator/research-evidence-coverage?window=all` / `monster.cmd research-coverage --window all`;
- `GET /operator/research-overlap?window=all` / `monster.cmd research-overlap --window all`.

None of these commands starts replay or mutates financial state.

## Phase 9.4.2 diagnostics and verified bottlenecks

The 2026-08-19 live audit classified the zero joint overlap as a mixture of
expected warmup and small research-only wiring/reporting defects. The context
gate requires 20 complete candles per symbol. Without historical seeding this
means approximately 100 minutes for 5m, 5 hours for 15m, 20 hours for 1h,
80 hours for 4h and 20 days for 1d. EMA50/SMA50 may remain absent until 50
candles, but they do not control the current 20-candle component gate. The
collector had seven complete 1h candles, one complete 4h candle and no complete
1d candle per symbol, so these components were correctly in `EXPECTED_WARMUP`.

The collector now has a bounded background warmup path for the next normal
restart. It reads at most 21 days of existing Binance 1m candles, accepts only
closed rows whose `close_time` and `received_at` are at or before the startup
cutoff, aggregates in one pass per symbol, and seeds only future research
snapshots. Seeded aggregates remain `BACKFILLED`; derived breadth, leadership
and RS are `RECONSTRUCTED`. Existing immutable snapshots are never rewritten.
The task is single-worker, yields between symbols, does not block the live
candle consumer, and skips symbols whose durable aggregate history is already
warm.

Relative Strength requires the asset return, BTC return, ETH return and
equal-weight market return for each of 15m/1h/4h/1d, with the complete configured
universe. Missing inputs now use explicit reason codes such as
`MISSING_ASSET_WINDOW`, `MISSING_BTC_BENCHMARK`,
`MISSING_ETH_BENCHMARK`, `MISSING_MARKET_BENCHMARK` and
`INSUFFICIENT_VALID_SYMBOLS`. It no longer becomes valid from the market-relative
field alone.

Stablecoin polling was running every 60 seconds and the 300-second stale limit
was correct. The low coverage came from repeated Coinbase USDT timeouts and a
missing fallback: Kraken USDC/USD plus Binance USDT/USDC could not reconstruct
USDT/USD (or the inverse combination). That public-data fallback is now explicit
and marked `RECONSTRUCTED`. Provider clock skew is handled by delaying evidence
availability to the later of provider event time and local receipt time; future
evidence is never pulled backwards. Diagnostics record the real source and
observation time in the research envelope without changing the older Phase 9.3
fingerprinted model.

Coverage windows accept `last_1h`, `last_6h`, `last_24h`, `current`,
`current_session`, `1h`, `6h`, `24h`, `7d` and `all`. Unknown values fail with an
explicit validation error; there is no `timedelta.max` fallback. A session that
began before a bounded window is intersected with that window instead of losing
its `STARTED` event. The denominator definition itself remains unchanged.

`snapshots_last_minute` is a rolling 60-second throughput counter. Around a
minute boundary it can contain two complete 12-symbol batches and therefore
show 24. `snapshots_rolling_60s`, `latest_batch_size` and the counter semantics
make this explicit. PostgreSQL grouping by `(symbol, as_of)` found no durable
duplicates; semantic snapshot identity still makes identical retries no-ops.

Additional read-only visibility:

- `GET /operator/research-diagnostics`;
- `monster.cmd research-diagnostics`;
- strategy readiness now includes percentage, first evaluable timestamp and
  missing requirements;
- the status endpoint uses indexed count/max queries and no longer decompresses
  the entire snapshot history.

The running production process was intentionally not restarted. Activation of
the warmup and provider fixes is `CODE_READY_RESTART_REQUIRED` at the next normal
operator-controlled restart.
