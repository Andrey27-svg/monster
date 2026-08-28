# Randomness Challenge Protocol v1

This document preregisters methodology only. It does not select a scientific
dataset, seal a trial, implement an entry selector, or run random/Monte Carlo
simulations. The canonical machine-readable contract is
`research/protocols/randomness-challenge-v1.json`.

## Research question and distinct claims

The primary question is: **Does baseline-v1 select entries with measurable
advantage over an appropriately matched random-entry null, when market data,
universe, capital, Risk Engine, position sizing, exits, execution assumptions and
costs are held constant?**

Selection edge and economic viability are independent. Statistical superiority to
random does not imply positive after-cost performance. Positive PnL on one period
does not establish selection edge.

## Primary null and attempt matching

The primary null is `MATCHED_ATTEMPT_BLIND_RANDOM`. Baseline and random consume the
same bound Challenge Tape and share period, universe, initial capital, Risk Engine,
sizing, position management, exits, evaluation-end close, historical execution,
fees, spread and slippage. Only entry selection changes.

An entry attempt is a selector candidate submitted to the common downstream
Risk/Execution path. It is not approval, execution, completed trade or winner. For
each UTC calendar day D, a simulation receives exactly the number of attempts
baseline emitted on D, but not baseline's exact timestamps. Risk may independently
approve, reduce or reject. Executed trades are deliberately not matched because
forcing them equal would bypass the shared Risk semantics and condition on a
downstream outcome.

Primary candidates are Challenge Tape rows with `blind_market_eligible=true`; the
selector may not use scanner selection. This tests Scanner + Decision Policy joint
selection against a neutral available-market null.

### Primary sampling contract

Within each UTC-day block, sampling is **without replacement**: one canonical Tape
row, identified by `(as_of, symbol, sequence)`, can create at most one attempt in a
simulation in that block. For baseline attempt budget `K`, the selector forms the
canonically ordered blind-eligible set for that day. If its capacity is below `K`,
the primary trial is invalidated fail-closed. It must not reduce `K`, switch to
replacement, borrow from another day, or expand eligibility.

The deterministic PRNG is derived from the simulation seed and block identity. It
selects `K` unique rows, after which selected rows are sorted by `(as_of, symbol,
sequence)` and replayed through the shared downstream financial path. This order
also resolves same-timestamp and same-symbol competing attempts; insertion or
process order is never used.

`K` is the count of actual baseline selector candidates submitted to the common
downstream Risk/Execution path in that UTC day. It is not the count of approvals,
executions, completed trades or winners. A selected candidate remains an attempt
when an existing position or causal portfolio/Risk state prevents entry. The common
path decides that outcome; the selector neither predicts it nor draws a replacement.

Selection cannot depend on future PnL, future Risk/execution results, or outcomes of
previous candidates. Only later chronological replay may depend on the portfolio
and Risk state causally produced by earlier attempts.

## Secondary controls and benchmarks

Diagnostic controls, which cannot rescue a failed primary hypothesis, are:

- scanner-conditioned random: isolates Decision Policy conditional on scanner;
- timing-only random: preserves symbol allocation, randomizes eligible timing in day;
- symbol-only random: preserves timing budget, randomizes eligible symbol.

No Trade, equal-weight Buy & Hold, and an already-existing honest simple technical
baseline are non-random economic references. They are excluded from the random
distribution; No Trade has no Monte Carlo distribution.

## Metrics and inference

The primary statistic is existing `NET_PNL_AFTER_COSTS_RUB`. Existing historical
execution/Paper accounting defines fees, spread, slippage and PnL; costs must not be
double counted. Secondary metrics are gross/net PnL, fees, gross/net expectancy per
completed trade, Profit Factor, max drawdown, turnover, exposure, attempts, Risk
approvals/reductions/rejections, executions, completed trades and wins/losses.
Undefined metrics are `null`, never artificial zero or infinity.

The preregistered one-sided empirical p-value is:

```text
p = (1 + count(random_net_pnl >= baseline_net_pnl)) / (simulation_count + 1)
```

Ties count against the baseline and the +1 correction is mandatory. Baseline
percentile uses one fixed midrank definition:

```text
100 * (count(random < baseline) + 0.5 * count(random == baseline)) / N
```

Statistical selection-edge evidence requires primary `p <= 0.05`. For `p > 0.05`,
the conclusion is “no statistically significant evidence of selection edge against
primary null,” not “proven random.” If p passes but net PnL is non-positive, report
better selection without economic viability. If PnL is positive but p fails, report
positive observed performance without established selection edge.

Economic assessment separately reports whether net PnL and net expectancy exceed
zero, costs relative to gross PnL, drawdown and comparisons with No Trade and Buy &
Hold. No profitability claim may be derived from the p-value alone.

## Simulation and seed contract

The development pilot is exactly 100 deterministic simulations and is explicitly
non-scientific. The sealed scientific target is exactly 10,000 primary-null
simulations. It cannot be silently reduced. A 16 GB implementation must use bounded
memory, deterministic batches, checkpoint/resume preserving simulation indices and
seeds, streaming aggregates, and disk-backed raw per-simulation results.

The future Trial Ledger binds a master seed before run. For zero-based canonical
simulation index `i`, seed_i is the unsigned 64-bit integer represented by the first
16 hex characters of SHA-256 over canonical JSON containing protocol version, trial
ID, master seed and simulation index. Python `hash()`, wall clock and outcome-based
seed selection are forbidden. Candidate order before sampling is `(as_of, symbol,
sequence)`.

## Dataset selection and binding

Scientific period selection may use completeness, venue availability, symbol
coverage, regime diversity, temporal integrity and infrastructure quality. It may
not use baseline PnL/return/win rate, random results, forward N or forward results.
A period with known baseline results is development/parity evidence only, not new
independent evidence.

No scientific dataset is selected by v1. Before sealing, the Trial Ledger must bind
Tape and dataset fingerprints, period, universe, timeframe, row and eligibility
counts, protocol and baseline-parity fingerprints, code/config fingerprints, seed,
10,000 count, primary null/metric, alpha and conclusion semantics. Lifecycle remains
`DRAFT -> bind Tape -> clean-tree check -> SEALED -> RUNNING -> COMPLETED` or
`INVALIDATED`. No trial is sealed now.

## Causality, invalidation and isolation

Selectors see only rows available at current `as_of`; future rows and returns are
forbidden. Negative shifts are labeled non-causal placebo/debug only and cannot be
scientific evidence.

After seal, lookahead, Tape/parity/protocol fingerprint mismatch, code/config
mismatch, changed Risk/execution/cost semantics, seed/count mismatch,
nondeterministic candidate order or corrupted artifacts invalidate the trial. It is
not repaired under the same trial ID; changed rules require a new version/trial.

The protocol package and artifact are research-only and are not imported by API,
runtime, forward, decision, Risk, Paper, websocket, features or scanner startup.
The current parity fingerprint is a preflight observation, not a permanent protocol
constant; each future sealed trial binds its actual verified parity artifact.
