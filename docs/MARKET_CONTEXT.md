# Phase 9.3 — Multi-Timeframe and Market Context

## Purpose and safety boundary

Phase 9.3 is an isolated research/shadow observation layer. It describes market
context but creates no trading signal. It is not imported by Scanner, Decision,
Risk, Paper, execution, or Phase 8.6. Its health always declares
`affects_financial_readiness=false`.

The layer rebuilds higher timeframes from existing closed Binance 1m candles in
PostgreSQL through read-only repository methods. It does not start a collector,
Uvicorn, replay, or background task. No database migration or financial table
change is required.

## Multi-timeframe aggregation

Supported UTC-aligned timeframes are `1m`, `5m`, `15m`, `1h`, `4h`, and `1d`.
For example, a 4h candle begins at 00:00, 04:00, 08:00, 12:00, 16:00, or 20:00
UTC; a daily candle is the UTC calendar day.

An aggregate uses the first open, maximum high, minimum low, last close, and the
sum of base/quote volume. It is `COMPLETE` only when every expected distinct 1m
candle is closed and was observed by `as_of`. A 59/60 hour is `PARTIAL`.
Forming candles, duplicate minutes, future observations, gaps, or a non-1m input
fail closed. There is no forward fill.

Aggregated candle provenance is:

- the common provenance when every minute agrees;
- `RECONSTRUCTED` plus an explicit breakdown when provenance is mixed;
- `RECONSTRUCTED` when no trustworthy range can classify a source row.

Backfilled inputs can never become `LIVE_OBSERVED` through aggregation.

## Timeframe features and states

Each timeframe context carries its timeframe and source candle boundary. It can
calculate candle return, SMA/EMA 20 and 50, 20-period realized log-return
volatility, normalized ATR14, 20-candle range position, distance from SMA20/50,
20-candle relative volume, five-candle momentum, and local high/low flags.
Unavailable history yields `UNKNOWN`; partial calculations are retained with
quality issues.

Frozen configuration version `market-context-v1` is fingerprinted. Initial
engineering thresholds were not optimized against PnL:

- trend/strong trend: combined current return and SMA20 distance at 0.1%/0.5%;
- momentum: five-candle return outside ±0.2%;
- realized volatility: LOW <0.1%, NORMAL <1%, HIGH <3%, otherwise EXTREME;
- relative strength: ±0.3% strong and ±1% very strong;
- leadership margin: 0.3%; broad/narrow participation: 67%/40%.

Trend, volatility, momentum, alignment, and leadership categories are structured
descriptions. They do not authorize an order.

## Multi-timeframe alignment

Trend states map deterministically from −2 (`STRONG_DOWN`) to +2
(`STRONG_UP`). At least three known timeframes are required. The mean produces
`FULL_BULL_ALIGNMENT`, `BULL_LEAN`, `MIXED`, `BEAR_LEAN`, or
`FULL_BEAR_ALIGNMENT`; opposite signs add an explicit disagreement. Dominant
volatility is the most severe known timeframe state.

## Breadth and relative strength

Breadth is calculated independently for every timeframe:

- positive symbols;
- valid symbols and configured universe;
- percent positive;
- above-SMA20 and above-SMA50 counts with their own valid denominators;
- new 20-candle highs/lows;
- median and equal-weight returns;
- cross-sectional dispersion.

`8 positive / 9 valid / 12 configured` is reported exactly that way. The 88.9%
ratio never implies 8/12.

Relative strength is `asset_return - benchmark_return` against BTC, ETH, and the
point-in-time equal-weight market on 15m, 1h, 4h, and 1d. Missing or future asset
or benchmark evidence produces `UNKNOWN`. It is not price momentum in disguise
and is not a recommendation.

Leadership is based on the 1h context and explicit breadth. It can describe
`NARROW_BTC_LED`, `ETH_LED`, `ALT_LED_RISK_ON`, `BROAD_PARTICIPATION`,
`NARROW_MARKET`, `RISK_OFF`, `MIXED`, or insufficient data.

## Stablecoin health

The bounded pilot uses three public unsigned GET requests:

- Coinbase Exchange `USDT-USD` ticker;
- Kraken public `USDCUSD` ticker;
- Binance market-data-only `USDCUSDT`, inverted to an approximate USDT/USDC.

Each observation has event/observed time, provenance, source and raw/content
fingerprints. The state thresholds are:

- within ±0.1%: `PEGGED`;
- ±0.1% to ±0.5%: `SLIGHT_PREMIUM` or `SLIGHT_DISCOUNT`;
- absolute deviation 0.5%–2%: `DEPEG_RISK`;
- absolute deviation ≥2%: `SEVERE_DEPEG`.

Data older than five minutes or direct sources disagreeing by more than 0.2%
fail closed to `UNKNOWN`. Short-term volatility requires more than a one-shot
sample; the pilot therefore reports it as insufficient rather than zero.

## Quote-asset adjustment

The auxiliary approximation is:

```text
approx_usd_adjusted_return =
    (1 + asset_usdt_return) * (1 + usdt_usd_return) - 1
```

It is available only when both returns share a valid point-in-time window. A
single current stablecoin quote is insufficient, so the pilot returns `null`.
This is an approximation, not a true executable USD price and does not change
production price accounting.

## Temporal integrity and coverage

Only complete candles with `close_time <= as_of` and `observed_at <= as_of` are
eligible. At 12:37 UTC, 11:00–11:59 is the latest valid 1h candle and
08:00–11:59 the latest valid 4h candle. The forming 12:00 buckets are forbidden.

Coverage is per symbol/timeframe over the explicit 48h pilot window:

```text
complete aggregates / expected UTC-aligned aggregates
```

Partial and missing counts are separate. This percentage does not claim
complete exchange history. Breadth uses the valid symbols at the snapshot, not
the historical coverage denominator. Stablecoin coverage is source availability
for the one-shot sampling policy.

## Storage and operator access

The source 1m rows remain only in PostgreSQL. The pilot stores no duplicate 1m
series, only compact higher-timeframe research aggregates and one immutable
snapshot in `artifacts/phase9_3`. Manifest/report files are create-once.

Read-only API routes:

```text
GET /operator/timeframes/{symbol}
GET /operator/market-context
GET /operator/market-breadth
GET /operator/stablecoins
GET /operator/context-coverage
```

Equivalent CLI commands are `timeframes`, `market-context`, `breadth`,
`stablecoins`, and `context-coverage`. While the intentionally untouched older
production process lacks these routes, CLI reads the immutable artifact locally.
Viewing never launches aggregation or network collection.

## Intentional exclusions

No strategy, threshold tuning, PnL optimization, financial wiring, private or
signed API, real/futures/margin trading, leverage, short, LLM, agent, GPU,
population/evolution, database migration, or heavy replay was added. Phase 9.4
is not started.
