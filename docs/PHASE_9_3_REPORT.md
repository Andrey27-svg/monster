# Phase 9.3 — Multi-Timeframe + Market Context Foundation

## Verdict

**DONE.** Research/shadow-only foundation is implemented and verified. The
canonical pilot context health is intentionally `PARTIAL`: the bounded 48-hour
input is enough for complete 1m/5m/15m/1h context, but not enough for the
configured long lookbacks on 4h and it contains no complete 1d candle. This is
a truthful data-coverage result, not a production failure.

Phase 9.3 is not wired to Scanner, Decision, Risk, Paper, execution, or the
active Phase 8.6 experiment.

## Architecture implemented

The new `monster.market_context` package is an isolated deterministic pipeline:

```text
stored normalized closed 1m candles
    -> UTC-aligned higher-timeframe aggregation
    -> per-timeframe features and explainable states
    -> multi-timeframe alignment
    -> breadth and equal-weight benchmarks
    -> relative strength and leadership
public stablecoin observations
    -> stablecoin health and auxiliary quote adjustment
all research evidence
    -> immutable MarketContextSnapshot + immutable pilot artifact
```

Main files:

- `src/monster/market_context/models.py` — immutable contracts, enums,
  versioned configuration, and fingerprints;
- `src/monster/market_context/aggregation.py` — deterministic UTC aggregation
  and completeness checks;
- `src/monster/market_context/service.py` — features, states, alignment,
  breadth, relative strength, leadership, and unified context;
- `src/monster/market_context/stablecoins.py` — bounded public GET-only
  observations;
- `src/monster/market_context/repository.py` — create-once immutable artifacts;
- `scripts/run_market_context_pilot.py` — one-worker, bounded, read-only pilot;
- `src/monster/api/app.py` and `src/monster/cli.py` — read-only inspection
  surface;
- `tests/market_context/` — deterministic Phase 9.3 regression suite.

## Timeframes and aggregation policy

Supported timeframes are `1m`, `5m`, `15m`, `1h`, `4h`, and `1d`.

- All buckets are UTC aligned.
- 5m/15m/1h/4h/1d require exactly 5/15/60/240/1440 distinct, closed,
  consecutive 1m candles respectively.
- The daily bucket is a calendar UTC day.
- OHLC uses first open, maximum high, minimum low, last close; base and quote
  volumes are summed.
- A candle can be used by point-in-time context only when it is `COMPLETE` and
  its close/observation time does not exceed `as_of`.
- A missing minute, duplicate minute, future observation, non-closed source,
  or forming higher-timeframe bucket fails closed. No forward fill is used.
- Incomplete evidence is retained as `PARTIAL`/`UNAVAILABLE` coverage, not
  silently promoted to complete data.

At `as_of=12:37 UTC`, the latest eligible 1h bucket is 11:00–11:59 and the
latest eligible 4h bucket is 08:00–11:59. The forming 12:00 buckets are
excluded.

## Features and explainable states

For each timeframe the layer calculates close return, SMA20/SMA50,
EMA20/EMA50, realized volatility over 20 returns, normalized ATR14, 20-candle
range position, distance from SMA20/SMA50, volume relative to its 20-candle
mean, five-candle momentum, and recent high/low flags.

The versioned `market-context-v1` configuration contains explicit,
fingerprinted thresholds. It maps evidence to:

- trend: `STRONG_DOWN`, `DOWN`, `FLAT`, `UP`, `STRONG_UP`, `UNKNOWN`;
- volatility: `LOW`, `NORMAL`, `HIGH`, `EXTREME`, `UNKNOWN`;
- momentum: `NEGATIVE`, `NEUTRAL`, `POSITIVE`, `UNKNOWN`;
- alignment: `FULL_BULL_ALIGNMENT`, `BULL_LEAN`, `MIXED`, `BEAR_LEAN`,
  `FULL_BEAR_ALIGNMENT`, `INSUFFICIENT_DATA`.

Thresholds were not fitted or optimized against PnL. The classifications are
market descriptions, not trading signals.

## Breadth and denominators

For every eligible timeframe, breadth includes positive-return percentage,
above-SMA20 and above-SMA50 percentages, local highs/lows, median return,
equal-weight return, and cross-sectional dispersion.

Each ratio exposes both `valid_symbols` and `configured_universe`. For example,
8 positives with 9 valid instruments in the configured 12-symbol universe is
reported as 8/9 = 88.9%, together with `configured_universe=12`; it is never
presented as 8/12. Missing/insufficient symbols are not silently put into the
denominator.

Canonical pilot breadth at the final `as_of`:

| Timeframe | Positive / valid / configured | Positive % | Equal-weight return | Dispersion |
|---|---:|---:|---:|---:|
| 1m | 1 / 12 / 12 | 8.33% | -0.00029105 | 0.00032310 |
| 5m | 3 / 12 / 12 | 25.00% | 0.00004999 | 0.00088710 |
| 15m | 0 / 12 / 12 | 0.00% | -0.00081523 | 0.00053510 |
| 1h | 9 / 12 / 12 | 75.00% | 0.00145815 | 0.00227210 |
| 4h | 10 / 12 / 12 | 83.33% | 0.00125187 | 0.00212480 |
| 1d | 0 / 0 / 12 | unavailable | unavailable | unavailable |

SMA50 breadth on 1h and SMA20/SMA50 breadth on 4h/1d correctly have zero valid
denominators because the bounded window does not contain their required
history.

## Relative strength and market leadership

For each symbol on 15m, 1h, 4h, and 1d, relative strength is:

- asset return minus BTC return;
- asset return minus ETH return;
- asset return minus the point-in-time equal-weight universe return.

Missing or temporally ineligible benchmark evidence produces `UNKNOWN`.
Relative-strength states are `VERY_WEAK`, `WEAK`, `NEUTRAL`, `STRONG`,
`VERY_STRONG`, and `UNKNOWN`.

Leadership uses explicit return-spread and participation thresholds to classify
`BTC_LED`, `ETH_LED`, `ALT_LED_RISK_ON`, `BROAD_PARTICIPATION`, `NARROW_MARKET`,
`RISK_OFF`, or `MIXED`. The final pilot 1h state was
`BROAD_PARTICIPATION`: BTC +0.2311%, ETH +0.2682%, alt equal-weight +0.1250%,
with 9/12 positive instruments.

## Stablecoin health and quote adjustment

The final public read-only sources were:

- Coinbase Exchange public `USDT-USD` ticker;
- Kraken public `USDCUSD` ticker;
- Binance public market-data-only `USDCUSDT` ticker, inverted to obtain the
  auxiliary USDT/USDC cross.

Only unsigned HTTP `GET` requests are issued through a dedicated client with
`trust_env=False`; there are no credentials, signed requests, private APIs, or
trading endpoints.

Final observations:

- USDT/USD = 0.99896, deviation -0.104%, `SLIGHT_DISCOUNT`, fresh;
- USDC/USD = 0.9998, deviation -0.020%, `PEGGED`, fresh;
- USDT/USDC = 0.99911079;
- no source failure or source disagreement was present;
- short-term stablecoin volatility was explicitly unavailable because the
  bounded pilot had only one point per direct source.

Stablecoin states are `PEGGED`, `SLIGHT_PREMIUM`, `SLIGHT_DISCOUNT`,
`DEPEG_RISK`, `SEVERE_DEPEG`, and `UNKNOWN`; their explicit thresholds and
staleness policy are versioned and fingerprinted.

For USDT-quoted pairs the auxiliary approximation is conceptually:

```text
approx_usd_adjusted_return = (1 + pair_return) * (1 + USDT/USD_return) - 1
```

It is deliberately null when a contemporaneous and previous quote observation
is unavailable. It does not alter production pricing/accounting and is not a
true consolidated USD price.

## Sample symbol snapshots

### BTC/USDT

- snapshot fingerprint:
  `a773be938e432b5fe28a1b0404888d110d8b55eacd8329f58d5d148a481a50c4`;
- alignment `MIXED`, score 0.25, dominant direction `FLAT`, volatility
  `NORMAL`;
- 1m -0.0483% (`FLAT`, `LOW`, `NEUTRAL`);
- 5m -0.0233% (`FLAT`, `LOW`, `NEUTRAL`);
- 15m -0.0528% (`FLAT`, `LOW`, `POSITIVE`);
- 1h +0.2311% (`UP`, `NORMAL`, `NEUTRAL`);
- 4h +0.2371%, but state remains `UNKNOWN` because only 9 complete candles are
  available;
- 1d unavailable.

### ETH/USDT

- snapshot fingerprint:
  `96c44e969e267cfa7d285975681681fcbae5e120bd6b60344a0025f41c5061c2`;
- alignment `MIXED`, score 0.25, dominant direction `FLAT`, volatility
  `NORMAL`;
- 1m -0.0594%; 5m -0.0100%; 15m -0.0772%; 1h +0.2682%;
- 4h +0.2249%, with insufficient history for a trusted long-lookback state;
- 1d unavailable.

### SOL/USDT

- snapshot fingerprint:
  `679343146afe9368855008c1e1e710072b417c64e9ef3d4ede459a3b0c249ba4`;
- alignment `BULL_LEAN`, score 1.0, dominant direction `UP`, volatility
  `NORMAL`;
- 1m -0.0784%; 5m +0.1835%; 15m -0.0916%; 1h +0.6197%;
- 4h +0.2760%, with insufficient history for a trusted long-lookback state;
- 1d unavailable.

## Coverage and bounded pilot

The canonical pilot used existing PostgreSQL 1m candles for the 12 configured
symbols over 48 hours, a single worker, and no replay or production process
control.

| Timeframe | Expected | Complete | Partial | Missing |
|---|---:|---:|---:|---:|
| 1m | 34,560 | 34,222 | 216 | 122 |
| 5m | 6,912 | 6,810 | 88 | 14 |
| 15m | 2,304 | 2,248 | 56 | 0 |
| 1h | 576 | 538 | 38 | 0 |
| 4h | 144 | 108 | 36 | 0 |
| 1d | 24 | 0 | 24 | 0 |

These ratios describe only the stated bounded observed period, not completeness
of the exchange's full historical archive.

Pilot measurements:

- start: `2026-08-18T12:09:11Z`;
- completion: `2026-08-18T12:09:51Z`;
- wall time: 39.632 s;
- 1m rows processed: 34,450;
- higher-timeframe aggregates materialized: 9,946;
- complete higher-timeframe candles: 9,704;
- partial higher-timeframe candles: 242;
- peak process RSS: approximately 343.9 MiB;
- average process CPU: approximately 8.06%;
- workers: 1;
- GPU used: no;
- database writes: 0;
- source failures in the canonical run: none;
- health: `PARTIAL`, because no symbol had sufficient complete evidence across
  all six configured timeframes;
- report fingerprint:
  `4e2fc4793b95725b5099651f90cc3ff0531843f81582b14b122711454f18a8fb`;
- config fingerprint:
  `bf022fb450ab8983cb32103c9295c595af001724fafab7615e7f64ee07391bf8`.

Two earlier create-once diagnostic artifacts were retained rather than
overwritten or deleted: the first exposed an unavailable Coinbase `USDC-USD`
product and led to the documented Kraken public fallback; the second exposed
an overly permissive health classification and led to the final fail-closed
coverage rule. Neither pass changed production or financial state. The final
canonical artifacts are under `artifacts/phase9_3/` and do not duplicate the
source 1m dataset.

## Temporal integrity and provenance

Every input must satisfy `observed_at <= as_of`; future/forming candles,
benchmarks, breadth, and stablecoin observations are rejected. Regression tests
also prove that changing future evidence cannot change an earlier snapshot.

Provenance is `LIVE_OBSERVED`, `BACKFILLED`, or `RECONSTRUCTED`. A bucket made
solely from backfilled minutes remains `BACKFILLED`; mixed-source aggregation is
conservatively `RECONSTRUCTED` and retains a provenance breakdown. The
canonical artifact contains all three provenance categories and never labels
reconstructed evidence as live.

## API and CLI

Read-only routes:

- `GET /operator/timeframes/{symbol}`;
- `GET /operator/market-context`;
- `GET /operator/market-breadth`;
- `GET /operator/stablecoins`;
- `GET /operator/context-coverage`.

Read-only CLI commands:

- `monster.cmd timeframes BTC/USDT`;
- `monster.cmd market-context`;
- `monster.cmd breadth`;
- `monster.cmd stablecoins`;
- `monster.cmd context-coverage`.

Because production was not restarted, the CLI correctly used the immutable
artifact fallback during verification. Normal CLI inspection never starts an
aggregation or replay. The independent context health is exposed as a
non-blocking shadow detail and cannot make financial readiness false.

## Storage, schema, and migrations

The implementation reuses stored normalized 1m candles and writes only
create-once research artifacts. No higher-timeframe or feature table was added,
no financial table was touched, and there is no database migration. Alembic
remains `20260817_0021 (head)`.

## Tests and compile checks

- Phase 9.3 tests added: 49 (minimum requested: 45);
- complete repository suite: **789 passed, 0 failed**;
- Python compile check: passed;
- the only test warning is a third-party FastAPI `TestClient` deprecation;
- artifact schema/fingerprint validation: passed.

Coverage includes all requested aggregation, boundary, gap, future/forming
candle, deterministic fingerprint, state, alignment, breadth denominator,
relative strength, benchmark timing, leadership, stablecoin, quote-adjustment,
point-in-time, provenance, outage-isolation, API-method, and no-financial-wiring
cases. One pre-existing Phase 9.2 readiness test fixture was made clock-relative
to remove its fixed-date timing flake; production derivatives logic was not
changed.

## Production safety before and after

Production was neither stopped nor restarted. Port 8000 remained owned by PID
17788, process start `2026-08-18T13:57:08.3475526+03:00`.

| Check | Before | After |
|---|---|---|
| Runtime | LIVE | LIVE |
| Database | OK | OK |
| Binance | WARN | WARN (non-blocking continuity warning) |
| Bybit | OK | WARN (non-blocking continuity warning) |
| `/ready` | true | true |
| Financial readiness | true | true |
| `new_risk_allowed` | true | true |
| Decision Engine | `PIPELINE_ACTIVE` | `ACTIVE` / `PIPELINE_ACTIVE` |
| Decision evaluations, last 1h | 477 (7.95/min) | 720 (12.0/min) |
| Phase 8.6 state | COLLECTING | COLLECTING |
| Phase 8.6 completed N | 0 | 0 |

Phase 8.6 identity remained:

- experiment id: `865af814-d8c4-5024-8758-fc0c76d6b689`;
- baseline-v1 fingerprint:
  `656b663e53a9dfa4041606648434aab1133168b0d83604cda0040cd229091445`;
- financial-config fingerprint:
  `a414e48889bcedb869566a997ce6e7843756852959fdcc706345757c55b4d59d`;
- experiment fingerprint:
  `bc57bb214150cd7a5718ebe907150fe12e32eb606501bfbe669b42231ff89021`.

No baseline, experiment, Decision, Scanner, Risk, Paper, or execution setting
was changed. No private exchange API, trading key, LLM, GPU, Population, or
Evolution component was introduced.

## Recommendation

Keep Phase 9.3 in shadow observation and accumulate enough closed history to
make 4h/1d long-lookback states complete. Monitor coverage, source freshness,
and fingerprint stability before considering any separately approved follow-up.
Do not wire this context into financial decisions and do not begin Phase 9.4
automatically.
