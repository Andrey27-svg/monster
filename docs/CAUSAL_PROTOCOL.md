# Monster causal protocol v1

Status: frozen before the first real-trade autopsy. Version:
`causal-protocol-v1`. The protocol fingerprint is the SHA-256 of the canonical
`CausalProtocolConfig`; changing any rule requires a new version and a new
autopsy revision.

## Purpose and language

An autopsy is a structured investigation, not proof of cause. It may say
`supports`, `is consistent with`, `preceded`, `followed`, `evidence favors`,
`cannot rule out`, or `insufficient`. It must not say `proved`, `definitely
caused`, or emit an uncalibrated causal probability.

`UNKNOWN` and `MULTIFACTOR_UNRESOLVED` are valid primary attributions. A win does
not prove good process; a loss does not prove bad process.

## Evidence

Permitted evidence is immutable or fingerprinted data already available to
Monster: normalized closed OHLCV, Paper fills/position, original Decision input
and reasons, Risk result, Regime/Shock observations, cross-exchange snapshots,
and bounded Phase-8 event/claim/provenance references. Full articles and hidden
reasoning are not copied into an autopsy.

Every hypothesis retains structured evidence for, evidence against, and missing
evidence. Source truth/reliability is metadata; it is not market-impact strength.
Copies increase spread but not independent confirmation.

## Knowledge modes

- `LIVE_KNOWLEDGE` uses `MONSTER_KNOWN_AT_TIME`: pre-entry evidence must have
  `first_seen_by_monster <= entry_time`.
- `RETROSPECTIVE_RESEARCH` may use `HISTORICAL_RESEARCH`, but every item first
  observed later is marked `not_known_live`.
- `MARKET_ONLY` forbids external event evidence.

Modes cannot be merged in one result.

## Time and causal ordering

The detected price-move onset and candidate-event time produce `PRECEDES`,
`COINCIDES`, `FOLLOWS`, or `UNKNOWN` plus the signed difference in seconds.
Coincidence tolerance is 60 seconds. Evidence observed after move onset cannot
strongly support the initial move. Post-exit information is diagnostic only and
never changes entry-process quality.

## Market comparison

For an interval, simple return is `end_close / start_close - 1`. The frozen v1
benchmark is:

```text
0.30 × BTC return + 0.20 × ETH return + 0.50 × equal-weight available universe return
```

Missing components are renormalized over available weights. The traded asset is
not removed from the universe; this conservative choice is fixed for v1.
Abnormal return is `asset_return - benchmark_return`. It describes relative
movement and does not prove an asset-specific cause. Breadth is the fraction of
available symbols moving in the benchmark direction.

## Significant movement

Move onset is the first closed 1m candle whose cumulative absolute return from
the entry reference exceeds `max(0.50%, 1.5 × pre-entry ATR14 / entry_price)`.
If ATR cannot be computed, the 0.50% floor remains. These thresholds are frozen
engineering priors and were not optimized against trade PnL.

## Hypothesis requirements

- `SYSTEMIC_MARKET_MOVE`: benchmark magnitude at least 0.50%, breadth at least
  60%, compatible asset direction, and preferably BTC/ETH/Regime/Shock timing.
- `ASSET_SPECIFIC_EVENT`: relevant scope/symbol, event preceding or coinciding
  with the move, material abnormal return (at least 0.50%), and source provenance.
- `EXCHANGE_SPECIFIC_EVENT`: material Binance/Bybit divergence (20 bps v1) while
  broad-market evidence is weak.
- `EXECUTION_COST_DAMAGE`: gross result non-negative but net result after fees
  negative. Spread/slippage already embedded in execution-price PnL is not
  subtracted again.
- `LATE_ENTRY`: at least 60% of the configured 15-minute pre-entry move occurred
  before entry, price is extended by the significant-move threshold, and/or a
  rapid reversal follows. Outcome is not an input.
- `FALSE_BREAKOUT`: entry is above the previous 20-candle high and price returns
  inside that range within five closed candles.
- `REGIME_TRANSITION`/shock timing uses only observations timestamped at or before
  the evaluated point.
- `NORMAL_STATISTICAL_LOSS/WIN`: no moderate process violation or unusual event,
  and movement remains within the deterministic volatility envelope.

Multiple hypotheses remain visible. Strength is categorical:
`INSUFFICIENT`, `VERY_WEAK`, `WEAK`, `MODERATE`, `STRONG`, `VERY_STRONG`.
No numeric causal probability is produced.

## Process and outcome

Process quality is computed only from evidence available at entry. Missing
decision/market evidence gives `UNKNOWN`; a deterministic late-entry, false
breakout, stale/gapped input or explicit process violation gives `BAD`; otherwise
complete valid entry evidence gives `GOOD`. Outcome quality is independently
`WIN`, `LOSS`, `FLAT`, or `UNKNOWN` from net accounting.

## Data quality and uncertainty

Unresolved market gaps produce `INSUFFICIENT_MARKET_DATA`. Partial external
coverage produces `INCOMPLETE_EXTERNAL_COVERAGE`, never “no news existed”. Missing
historical depth produces `ORDERBOOK_EVIDENCE_UNAVAILABLE`; no book is fabricated.
Quality is reported separately for market, external, timing, source,
cross-exchange, and overall evidence.

## Immutability

Identity includes mode plus protocol/config/code/schema versions and a combined
evidence fingerprint over trade/fills, frozen entry thesis, market dataset and
gap set, intelligence snapshot/coverage, Regime/Shock observations and
cross-exchange snapshots. Wall-clock analysis time is excluded. Identical inputs
are idempotent. Changed evidence creates a linked revision and marks the previous
result `STALE_EVIDENCE`; no old autopsy or experience record is rewritten or
deleted. Aggregate experience counts only the latest revision per logical trade.

This protocol creates descriptive experience only. It cannot change Features,
Scanner, Decision, Risk, Paper, source reliability, strategy parameters, symbol
eligibility, or execution.
