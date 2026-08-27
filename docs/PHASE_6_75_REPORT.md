# Phase 6.75 — Multi-Exchange Market Intelligence

## 1. Verdict

**DONE.** Binance Spot remains the only analytical/execution reference. Bybit Spot is
implemented as an independent public-data, read-only, shadow-only observation layer.
Phase 7 was not started and no 30-day replay was run.

## 2. Changed files

- Core/config: `common/fingerprint.py`, `common/config.py`, `.env.example`.
- Market: `venue.py`, `provider.py`, `binance_venue.py`, `bybit.py`,
  `multiexchange.py`, `history.py`, `live.py`, `observer.py`, `repository.py`.
- Baseline isolation: `features/service.py`, `storage/candles.py`.
- Persistence/API: `storage/models.py`, `storage/multiexchange.py`, `api/app.py`.
- Operations: `backfill_bybit_history.py`, `analyze_multiexchange_history.py`,
  `smoke_multiexchange.py`.
- Tests: Bybit normalization/orderbook/retry, Binance regression, venue mapping,
  cross-exchange calculations, no-look-ahead, manifests, API, source isolation,
  persistence/idempotency/retention.
- Documentation: `README.md`, `ARCHITECTURE.md`, this report.

## 3. Migration and Alembic

Migration `20260811_0013` adds only `cross_exchange_observations`: compact canonical
gzip payload, content fingerprint PK, query projection and indexes. Upgrade was applied
to real PostgreSQL. `alembic current == heads == 20260811_0013`.

Persistence is insert-idempotent and strictly bounded to the configured latest 4,096
content-addressed observations. Retention order is deterministic `(as_of,
snapshot_fingerprint)`. Raw order books are not persisted.

## 4. Architecture

Accepted path remains unchanged:

`Binance -> MarketObserver -> OHLCV(source=binance) -> Features -> Scanner -> baseline-v1 -> Risk -> Paper`.

New sidecar:

`Binance event tap/depth + Bybit public Spot WS/REST -> canonical venue models -> shadow intelligence -> bounded audit/read-only API`.

The sidecar has no dependency edge into Features, Scanner, Decision, Risk, pricing,
fills, or orders. `/ready` reports the sidecar but marks `affects_readiness=false`.

## 5. Binance regression

The proven Binance provider is retained. A venue facade and legacy adapter round-trip
trades and candles without changing the pre-6.75 `MarketUpdate`/`Candle` dumps.
Feature reads are explicitly `source=binance`. Tests prove that adding Bybit candles
with identical times cannot change a Binance `FeatureSnapshot`.

Therefore the `baseline-v1` configuration fingerprint and decision inputs remain
unchanged. No baseline tuning was performed.

## 6. Bybit adapters

Implemented public Spot only:

- historical REST 1m klines, Decimal normalization and chronological ordering;
- live `publicTrade`, preserving `i`, `T`, `S`, price and quantity;
- live `kline.1`, preserving start/end, turnover and `confirm`;
- REST depth snapshot and WS order-book snapshot/delta lifecycle;
- snapshot reset, `u=1` reset, quantity-zero deletion, duplicate update idempotency,
  regression rejection and bounded depth;
- public WebSocket heartbeat, max 10 subscription args per request, capped reconnect;
- bounded REST retries/backoff/jitter and 429/10006 counters.

The Bybit inclusive `end` plus newest-first ordering exposed a page-boundary defect
during the first import (1,439/1,440). The adapter now projects the normalized
exclusive end to `end-1ms`; resumable import repaired every missing first candle.

## 7. Historical coverage

Reference range: `2026-08-07T00:00:00Z` through `2026-08-08T00:00:00Z`.

- 12 Binance ranges × 1,440 candles: READY;
- 12 Bybit ranges × 1,440 candles: READY;
- missing/gapped/forming rows: 0;
- synchronized shadow samples: 17,280;
- manifest fingerprint: `4e1df4f61de102d8100caf4991caa30431a5e13a12a0732cf9a997b98da68577`;
- reference-method violations: 0.

An additional 2026-08-10 12×1d range also passed 24/24 READY and 17,280 samples.

## 8. Live Binance health

Final bounded 60-second application smoke (after startup recovery):

- connection: HEALTHY, reconnects 0;
- events: 2,678 total / 2,678 accepted;
- trades 2,517; kline events 121; bounded REST books 40;
- REST errors 0; continuity gaps 0; clock anomalies 0;
- `/ready=true`, database/candles/gaps/features all critical checks true.

Raw trades for ADA and LINK were stale at the final instant and appeared only as the
intended non-blocking warning.

## 9. Live Bybit health

- connection: HEALTHY, reconnects 0;
- events: 6,263 total / 6,263 accepted;
- trades 242; kline events 120; order-book events 5,901;
- REST errors 0; rate-limit events 0; continuity gaps 0; clock anomalies 0;
- latest trades and order books were fresh for the monitored universe.

No repeated venue-aware trade ID was observed in the smoke (`duplicate_trade_ids=0`).

## 10. Cross-exchange model

`CrossExchangeSnapshot` contains canonical symbol/as-of, both complete venue
observations, explicit reference price/method, absolute difference, symmetric bps
divergence, spread difference, quote-volume ratio, depth/liquidity ratio, freshness
difference, consensus/anomaly states, source fingerprints and snapshot fingerprint.

No input is silently dropped and no two venue prices are averaged. Binance is the
explicit primary reference; Bybit is only an explicit fallback when Binance is absent.

## 11. Formulas

- Price divergence bps: `2 * abs(Binance - Bybit) / (abs(Binance) + abs(Bybit)) * 10000`.
- Spread bps per venue: `(best_ask - best_bid) / mid * 10000`.
- Spread difference: absolute difference of venue spread bps.
- Quote-volume comparison: `Binance quote volume / Bybit quote volume`.
- Depth/liquidity comparison: bounded Binance total quote depth / bounded Bybit total
  quote depth.
- Imbalance: `(bid_quote_depth - ask_quote_depth) / total_quote_depth`.

Thresholds are immutable/config-fingerprinted: minor 5 bps, significant 20 bps.

## 12. 12-symbol × 1d observational results

| Symbol | Mean bps | Median | p95 | p99 | Max | >=5 bps | >=20 bps |
|---|---:|---:|---:|---:|---:|---:|---:|
| BTC | 0.4761 | 0.4080 | 1.1711 | 1.4629 | 3.3153 | 0 | 0 |
| ETH | 0.5362 | 0.4207 | 1.3978 | 1.9313 | 4.1521 | 0 | 0 |
| SOL | 1.0391 | 1.3550 | 2.7296 | 4.0775 | 5.4488 | 3 | 0 |
| BNB | 1.3129 | 1.1801 | 3.2231 | 4.8958 | 7.5940 | 13 | 0 |
| XRP | 1.0460 | 0.9729 | 2.8979 | 3.8659 | 6.8143 | 2 | 0 |
| DOGE | 1.4287 | 1.4350 | 4.2799 | 5.7045 | 10.0179 | 15 | 0 |
| ADA | 2.8987 | 4.9346 | 9.9059 | 10.0251 | 15.0038 | 254 | 0 |
| AVAX | 1.9842 | 1.5573 | 4.6718 | 6.2510 | 12.4166 | 46 | 0 |
| LINK | 2.7137 | 2.4361 | 6.1091 | 8.5916 | 15.8103 | 128 | 0 |
| DOT | 5.3474 | 4.9140 | 11.1310 | 13.4878 | 18.3430 | 650 | 0 |
| LTC | 1.5339 | 2.1836 | 4.3898 | 4.4092 | 8.7970 | 12 | 0 |
| BCH | 3.1346 | 4.6221 | 9.2764 | 13.8857 | 18.5357 | 153 | 0 |

## 13. Aggregate price divergence

Across 17,280 synchronized closes: mean 1.9543 bps, median 1.2538, p95 6.1747,
p99 10.0908, maximum 18.5357. There were 1,276 minor-or-higher observations and
zero significant (>=20 bps) observations. DOT had the highest persistent divergence;
this is a research finding only and did not change the strategy.

## 14. Spread and liquidity

Historical 1m OHLCV has quote volume but not historical order-book depth/spread, so no
synthetic historical spread/depth was invented. Mean Binance/Bybit quote-volume ratios
ranged from about 6.61 (DOT) to 188.95 (BNB); this describes feed candle turnover and
is not an execution-liquidity promise.

Live books provided real spread/depth comparisons. One final snapshot example:
BTC Binance 63,983.675 vs Bybit 63,971.15, divergence 1.9577 bps, spread difference
0.0141 bps and Binance/Bybit bounded-depth ratio 1.3999.

## 15. Missing, gaps and stale data

Reference historical dataset: none. Final live cross-exchange snapshots contained both
venues for all 12 symbols and were NORMAL. Stale ADA/LINK raw trades were separately
visible but did not invalidate fresh analytical candles/features. Future-timestamp
tolerance is 5 seconds for already received live events; explicit historical `as_of`
remains strict.

## 16. Reconnect and rate limits

Final live smoke: zero reconnects, rate limits, REST errors and gaps on both venues.
Failure paths are independently stateful and tested. A Bybit failure degrades only the
shadow layer; it does not change Binance analytical readiness.

## 17. Financial equivalence

Per the instruction not to run a new replay, the accepted persisted experiment
`87f44794-d93c-57e4-9190-588d7b8a5b9a` was re-read, while the new shadow observer ran
over its exact 2026-08-07…08 reference market range.

| Metric | Binance-only | Binance + Bybit shadow |
|---|---:|---:|
| Trades | 1 | 1 |
| Gross realized PnL | -0.647557826022432204 RUB | -0.647557826022432204 RUB |
| Fees | 0.199352442173977568 RUB | 0.199352442173977568 RUB |
| Net PnL | -0.846910268196409769 RUB | -0.846910268196409769 RUB |
| Ending equity | 999.153089731803590231 RUB | 999.153089731803590231 RUB |
| Gross expectancy | -0.647557826022432204 RUB/trade | same |
| Net expectancy after fees | -0.846910268196409769 RUB/trade | same |

This equality is exact rather than tolerance-based: the shadow sidecar has no output
edge into financial services, uses separate source-aware reads, and the baseline input
isolation is regression-tested. The persisted baseline result was not rewritten.

## 18. Resources

- 12×1d shadow runtime: 14.20 s; peak RSS 190.15 MiB; one process; no GPU.
- Historical analysis DB growth: 0 bytes (`persist=False`).
- Reference Bybit import: 24 public requests, 0 rate limits; 17,280 rows.
- Second Bybit day increased the shared OHLCV relation by about 2.45 MiB for 17,280
  rows (representative measured delta).
- Current compact cross-exchange relation: 974,848 bytes / 553 rows after live smokes;
  hard retention cap 4,096 rows.
- All hot queues, trade-id sets, order books, metric windows and audits are bounded.

## 19. Tests

`pytest`: **238 passed**. `compileall`: passed for `src`, `migrations`, `scripts`, and
`tests`. Real PostgreSQL migration and public dual-venue live smoke passed.

## 20. Known limitations

- Historical comparison is candle-close/quote-volume based; historical L2, latency,
  queue position and market impact are unavailable.
- Live Binance depth is periodic REST snapshot; Bybit depth is WS snapshot/delta.
- Venue dominance and divergence thresholds are descriptive, not predictive.
- Persistent audit keeps only the configured latest observations; it is not a raw-feed
  warehouse.
- Only Spot, 1m candles and the configured 12 USDT pairs are supported.

## 21. Security

No API keys, signatures, private endpoints, account endpoints, orders, withdrawals,
futures, leverage, shorts or real trading were added. All exchange calls are public and
read-only.

## 22. Readiness recommendation

Phase 6.75 can be accepted. Keep `shadow_mode=true` through the next research period.
Do not feed divergence into `baseline-v1`, Risk or Paper without a separate versioned
experiment and explicit acceptance criteria. Phase 7 remains out of scope.

## Official protocol references

- [Binance Spot WebSocket streams](https://developers.binance.com/docs/binance-spot-api-docs/web-socket-streams)
- [Binance Spot REST market data](https://developers.binance.com/docs/binance-spot-api-docs/rest-api/market-data-endpoints)
- [Bybit V5 market kline](https://bybit-exchange.github.io/docs/v5/market/kline)
- [Bybit public trades](https://bybit-exchange.github.io/docs/v5/websocket/public/trade)
- [Bybit public klines](https://bybit-exchange.github.io/docs/v5/websocket/public/kline)
- [Bybit order-book snapshot/delta](https://bybit-exchange.github.io/docs/v5/websocket/public/orderbook)
- [Bybit WebSocket connectivity](https://bybit-exchange.github.io/docs/v5/ws/connect)
- [Bybit rate limits](https://bybit-exchange.github.io/docs/v5/rate-limit)
