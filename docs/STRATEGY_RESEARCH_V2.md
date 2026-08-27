# Strategy Research v2 — Phase 9.4

## Status and safety boundary

Phase 9.4 is a research-only hypothesis layer over immutable Phase 9.2
derivatives evidence and Phase 9.3 market-context evidence. It is not a live
strategy, does not replace `baseline-v1`, and has no dependency edge into
Scanner, Decision, production Risk, Paper, execution, or Phase 8.6 enrollment.

The Phase 9.1.1 technical-only families all failed on their development sample:
Trend, Breakout, Mean Reversion, Volatility Expansion, Relative Strength,
Multi-Horizon Momentum, and frozen `baseline-v1` were all `REJECT`. Phase 9.4
therefore does not adjust their RSI/EMA/volume thresholds. Every v2 hypothesis
requires genuinely new derivatives and/or multi-timeframe market context.

## Data-availability firewall

The audit is performed before strategy evaluation and uses only saved immutable
artifacts. `observed_at <= as_of` is mandatory, forming 4h candles are forbidden,
and absent context is never replaced with a neutral value.

| Evidence | Exact available period | Count | Symbols | Historical status |
|---|---|---:|---:|---|
| Phase 9.1.1 spot control | 2026-07-09 00:00 — 2026-08-08 00:00 UTC | 524,400 candles | 12 | complete old development window; not contemporaneous |
| Phase 9.3 complete higher-timeframe candles | 2026-08-16 12:10 — 2026-08-18 12:04:59.999 UTC | 9,704 | 12 | partial; no complete 1d history |
| Market context/breadth/relative strength | 2026-08-18 12:09:51.105404 UTC | 1 snapshot | 12 | no historical snapshot series |
| Stablecoin health | 2026-08-18 12:09:48.258573 — 12:09:51.105404 UTC | 3 observations | 2 stablecoins | one sample only |
| Funding | 2026-08-08 16:00 — 2026-08-18 08:49:18.179 UTC | 744 | 12 | backfilled + final live |
| Open interest | 2026-08-18 07:45 — 08:49:31.772 UTC | 336 | 12 | approximately one hour |
| Basis inputs | 2026-08-18 08:49:17.001 — 08:49:18.471 UTC | 36 | 12 | one final cross-venue snapshot |

The only derivatives snapshots precede the only market-context snapshot by more
than three hours. The preregistered freshness limit is 600 seconds. Consequently:

- joint point-in-time evaluable minutes: **0**;
- eligible coverage: **0 / 2,879 minutes = 0%**;
- primary financial research run: **forbidden**;
- only a bounded functional sanity pass is permitted.

This percentage describes the selected Phase 9.3 observed period only. It does
not claim 0% coverage of the exchange's full historical archive.

## Preregistered hypotheses

Exactly one primary config exists per family. There is no grid search, random
search, Bayesian search, evolution, or post-result threshold change.

### Leverage buildup continuation

Economic idea: price and OI rise together while funding/basis remain
non-extreme, breadth supports the move, and 1h/4h context does not contradict
it.

- 1h return >= 0.20%;
- 15m OI change from 0.50% through 2.50%;
- funding `NEUTRAL` or `POSITIVE`, not strongly positive;
- basis absolute percentage <= 0.30% and not extreme;
- 1h trend up, 4h not down/unknown;
- 1h positive breadth >= 60%.

Config fingerprint:
`492e2e9f9bc94ead6c6bce74fccda9db3bbd86d61a137c482b2683c97ab87a94`.

### Frozen baseline-copy + crowding filter

Entry logic remains a research copy of the preregistered baseline entry. The
new context filter blocks it when funding is strongly positive, 15m OI growth
is at least 2%, basis is extreme, breadth is below 40%, or alignment is bearish.
Production baseline code/config is not changed.

Config fingerprint:
`70fa2ab37b7f40fcf9722103ca91010fcd1ed8b292e6ce480a4e4aab8a703ebd`.

### Deleveraging recovery

Requires prior `DELEVERAGING`/`LIQUIDATION_STRESS`, prior volatility stress,
funding normalization, contracted/stable OI, non-deteriorating 15m/1h price
structure, and recovering breadth of at least 50%. A price fall alone is not an
entry.

Config fingerprint:
`ff43ec087d3330b629e61eddd9476fec6ff9467a569b9316a6a5ad708e4c791d`.

### Broad market participation

Requires asset 1h return >= 0.10%, equal-weight market return >= 0.05%, positive
breadth >= 67%, broad/alt-led leadership, non-weak relative strength, and
supportive 1h/4h trends. It distinguishes broad participation from a single-coin
pump.

Config fingerprint:
`2e6ec968f0d91d4ca4787e086a59abc8d600907ed11a8220dd53e9f15edcdbb4`.

### Relative strength + derivatives confirmation

The asset must beat BTC, ETH, and the equal-weight market by at least 0.30%,
have `STRONG`/`VERY_STRONG` relative strength, stable/rising OI, non-extreme
funding/basis, and positive 1h context. This is not the Phase 9.1.1 relative-
strength strategy.

Config fingerprint:
`b1ffd1482e832893adb2452be1c7878fea8684c5d116d607a815dec0cc022661`.

### Multi-timeframe pullback in risk-on

Requires complete positive 4h and 1d context, positive 1h trend, a bounded
-1.00% through -0.05% pullback on both 5m and 15m, breadth >= 67%, broad/alt-led
market, strong relative strength, and non-extreme 15m volatility. It seeks a
continuation after a pullback, not a late breakout.

Config fingerprint:
`3286e9b6af3be582de7d6f5c1cec04028d21b10a9edf12ea4bd9318282f02d6c`.

### Stablecoin stress filter

The optional deterministic filter blocks research risk if USDT or USDC is
`DEPEG_RISK`/`SEVERE_DEPEG`, permits healthy known states, and returns
`INSUFFICIENT_DATA` for unknown stablecoin context. It is not an entry signal and
is not connected to production Risk.

## Common economics, risk, and exit

All future financial comparisons must share the same contracts:

- historical close approximation;
- spread 5 bps;
- slippage 5 bps;
- fee 10 bps;
- RUB/USDT 80;
- execution fingerprint
  `e4b5ed49ecd66f2e35f24c4870a65f39851961d220028820c1dc82fb9f5a7b87`;
- existing deterministic research Risk adapter/config fingerprint
  `2a65fbfd121d48d4c8476b119ab897ee379e1ce97ac7e5f09c21857b1e031ca7`;
- shared exit: stop at max(close - 2 ATR, recent low - 0.25 ATR), half at +1R,
  full at +2R, maximum hold 60 minutes;
- exit fingerprint
  `0651669e28198368f80bcb0d493b5862eec3cd03dc22ab0e1d6378b45b560b50`.

Because no financial run was allowed, no fill, cost, risk, or exit was executed.
The contracts are preregistered for a future comparable dataset, not reported as
observed performance.

## Candidate gate

The immutable gate was sealed before the sanity result:

- at least 30 completed trades;
- context coverage >= 80%;
- net expectancy after costs > 0;
- profit factor > 1;
- return > Cash;
- maximum drawdown <= 10%;
- cost/gross-profit ratio <= 50%;
- at least 3 profitable symbols;
- maximum one-symbol concentration <= 50%;
- trades in at least 2 chronological blocks.

Gate fingerprint:
`37b35291fe490d2aa8b8bff813277c11c8bcd773a6e4d7e1fd7da83a9fe83577`.
The gate must not be weakened after results.

## Deterministic explanations

Each evaluation records strategy/config identity, `as_of`, conditions, separate
derivatives/timeframe/breadth/relative-strength/stablecoin views, common Risk
status, shared exit identity, reason codes, and a content fingerprint. A future
completed trade would retain the same structure plus exit reason. No LLM is used.

## Interpretation

`PROMISING` or `SHADOW_CANDIDATE` would still not prove edge. It would only
permit a separately approved Parallel Shadow Arena on untouched forward data.
Phase 9.4 produced no financial evidence and no candidate. **NO EDGE PROVEN.**
