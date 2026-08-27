# Phase 9.2 — Derivatives Intelligence Foundation

## Status and safety boundary

This module is a research/shadow-only observation branch. Monster remains
spot-first. Derivatives evidence is not imported by Scanner, Decision, Risk,
Paper, execution, or the Phase 8.6 forward experiment. Provider failure is
reported separately and never changes financial readiness.

The provider implements only public, unsigned HTTP `GET` market-data calls. It
contains no API-key, signing, order, position, margin, withdrawal, or futures
trading capability. The bounded pilot is an explicit one-shot script; it is not
started by the application lifespan and does not start Uvicorn or write to
PostgreSQL.

## Architecture

```text
Binance/Bybit public market data
              |
      bounded GET-only provider
              |
 strict normalization + explicit instrument identity
              |
 append-only immutable observations.jsonl
              |
 deterministic point-in-time service
              |
 immutable snapshots / coverage / health
              |
 read-only API and Operator CLI
```

`src/monster/derivatives/models.py` owns immutable contracts and the versioned
threshold configuration. `normalization.py` owns exchange-specific parsing,
`provider.py` owns bounded public acquisition, `service.py` owns temporal
selection and calculations, and `repository.py` owns file-backed immutable
research artifacts.

Spot and perpetual instruments are deliberately separate identities. Each
identity records asset, canonical symbol, venue, quote asset, spot instrument,
perpetual instrument, and both venue symbols.

## Public sources and bounded pilot

Binance public endpoints:

- `/fapi/v1/premiumIndex`: current indicative funding and perpetual mark price;
- `/fapi/v1/fundingRate`: last 30 settled funding events;
- `/fapi/v1/openInterest`: current OI;
- `/futures/data/openInterestHist`: 13 five-minute OI samples;
- `/api/v3/ticker/price` on `data-api.binance.vision`: spot price.

Bybit public endpoints:

- `/v5/market/tickers?category=linear`: indicative funding, OI and mark price;
- `/v5/market/tickers?category=spot`: spot price;
- `/v5/market/funding/history`: last 30 settled funding events;
- `/v5/market/open-interest`: 13 five-minute OI samples.

The single pilot is capped at two concurrent requests and 80 HTTP attempts. A
successful first pass for 12 symbols uses 64 logical requests. Only 429 and 5xx
responses receive at most one short retry. The client has a ten-second timeout,
does not follow redirects, and ignores proxy environment settings. These bounds
are pilot safeguards, not a claim that they are exchange rate limits.

Binance and Bybit publish live liquidation data over public WebSocket streams.
The parsers and capability contracts exist, but the one-shot REST pilot does not
open another long-running WebSocket beside production. Neither exchange exposes
a complete equivalent public REST liquidation history for this pilot. Therefore
liquidation history and its denominator remain explicitly `PARTIAL` or
`UNAVAILABLE`; zero is never invented.

## What the observations mean

Funding is the periodic transfer between long and short holders of a perpetual
contract. Positive funding usually means longs pay shorts; negative funding
usually means the reverse. It is positioning context, not a buy/sell rule.

Open interest (OI) is the outstanding derivatives position quantity. Units are
explicit: Binance historical/current contracts are retained as `CONTRACTS`,
Bybit linear OI as `BASE_ASSET`, and a separately supplied value as
`QUOTE_NOTIONAL`. Values with ambiguous or incompatible units are not compared.

Liquidations are forced position closures. Side is normalized to the side of the
position that was liquidated, with positive quantity, price, and notional.
Absence of a live stream is unknown evidence, not an observation of zero.

Basis compares contemporaneous perpetual and spot prices:

```text
basis_abs = perpetual_price - spot_price
basis_pct = (perpetual_price / spot_price - 1) * 100
```

The calculation is unavailable when timestamps differ by more than ten seconds.
No later spot price is joined to an earlier historical perpetual observation.

Price and OI combinations can support hypotheses such as leverage buildup,
covering, short opening, or deleveraging, but price direction alone is not part
of this foundation and none of those hypotheses is a trading instruction.

## Deterministic metrics and thresholds

Configuration version `derivatives-intelligence-v1` and its canonical SHA-256
fingerprint are embedded in every snapshot. Initial engineering thresholds were
chosen before the pilot and were not optimized against PnL:

| Metric | Definition / threshold |
|---|---|
| Funding level | latest indicative rate, or latest settled rate if unavailable |
| Funding z-score | population z-score vs settled history; at least 5 points |
| Funding neutral / strong | absolute rate <= 0.00005 / >= 0.0005 |
| OI 5m, 15m, 60m | `current / latest_at_or_before_cutoff - 1`, same explicit unit |
| OI acceleration | 5m change minus one-third of 15m change |
| OI stable / rapid | absolute change <= 0.002 / 15m rise >= 0.02 |
| Basis neutral / extreme premium | absolute basis <= 0.05% / basis >= 0.50% |
| Liquidation window | trailing 15 minutes, only actually observed events |
| Liquidation imbalance | `(short_notional - long_notional) / total_notional` |
| Dominance / stress | absolute imbalance >= 0.25 / total >= 100,000 USDT estimate |
| OI stress | absolute 60m change >= 0.05 |
| Stale | latest observation older than 600 seconds |

Leverage stress is an explainable categorical state, not a magic score. A
liquidation-notional stress condition is `HIGH`; two of material OI change,
extreme funding, and extreme basis are `HIGH`; one is `ELEVATED`; missing core
inputs are `UNKNOWN`. Reason codes accompany every classification.

Market state and funding/OI/basis/liquidation classifications are structured
descriptions. They do not create an action. Cross-exchange agreement is
`CONSISTENT`, `MIXED`, `CONFLICT`, or `INSUFFICIENT_DATA`; conflicting polarities
are retained rather than blindly averaged.

## Temporal and data integrity

Every observation separates `event_time`, exchange/source time, `observed_at`,
and `recorded_at`, and has a raw-source fingerprint plus a sealed observation
fingerprint. A snapshot at `as_of` selects only evidence satisfying both
`observed_at <= as_of` and `event_time <= as_of`. The boundary is inclusive.

Historical endpoint rows are `BACKFILLED`; current responses and live events are
`LIVE_OBSERVED`; deterministic reconstruction can be labeled `RECONSTRUCTED`.
Backfill never pretends to have been known live. Duplicate fingerprints and
out-of-order events are rejected. Naive/future timestamps, negative OI, invalid
prices, invalid quantities, unit ambiguity, stale values, and excessive basis
skew fail closed or produce explicit quality warnings.

An immutable snapshot fingerprint is computed from its complete semantic
payload. Equal evidence, configuration, symbol, and `as_of` produce the same
fingerprint. Mutation is forbidden by the model contract.

## Coverage semantics

Coverage is reported per venue, symbol, and data type. It includes first/last
observation, actual/live/backfilled observations, expected/missing observations
when an honest denominator exists, classification, and warnings.

- Funding denominator: settled events expected inside the returned bounded
  history, using the median observed instrument funding interval.
- OI denominator: five-minute intervals inside the explicitly returned/requested
  pilot window.
- Liquidation denominator: unavailable because events are event-driven and the
  bounded pilot has no complete public historical feed.

These ratios describe only the explicit bounded pilot window. They do not claim
completeness of all exchange history or of periods when no collector was live.

## Storage, API, and CLI

The MVP uses no migration. `artifacts/phase9_2/manifest.json` and `pilot.json`
are create-once immutable files; `observations.jsonl` is append-only and
fingerprint-deduplicated. No financial database table or contract changes.

After a normal later operator-controlled deployment, read-only routes are:

```text
GET /operator/derivatives
GET /operator/derivatives/{symbol}
GET /operator/derivatives-coverage
```

The current production process is intentionally not restarted for Phase 9.2.
The Operator CLI first tries those routes and then reads the immutable artifact
locally when the still-running older process returns 404:

```powershell
.\monster.cmd derivatives
.\monster.cmd derivatives BTC/USDT
.\monster.cmd derivatives-coverage
```

All paths are read-only and do not trigger collection or replay. Derivatives
health is separate (`HEALTHY`, `DEGRADED`, `PARTIAL`, `UNAVAILABLE`) and always
declares `affects_financial_readiness=false`.

## Intentional exclusions

There is no futures/margin trading, leverage, shorting, private API, signed
request, order or position method, financial configuration change, strategy
tuning, PnL optimization, Decision/Scanner/Risk/Paper/forward wiring, LLM, agent,
GPU use, migration, or historical trading replay. Phase 9.3 is not started.
