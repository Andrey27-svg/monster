# Monster forward evaluation protocol v1

Status: frozen before collection of the first Phase 8.6 forward trade. Version:
`forward-evaluation-v1`. This is forward validation: observation of genuinely
new Paper trades after the rules and fingerprints are sealed. It is not strategy
training, optimization, TEST, HOLDOUT, or evidence of profitability.

## Enrollment and denominator

The forward lifecycle begins at the first successful live Paper `OPEN_LONG` fill
whose timestamp is at or after `sealed_at`. Enrollment occurs immediately after
the Paper transaction and Risk finalization are durable and only when the entry
snapshot is persisted. The fill must link to an executed `baseline-v1` Decision,
an executed Risk approval, the target account, the sealed universe, and a live
runtime. Replay, synthetic/manual-test, pre-seal, corrupt, duplicate, config-
mismatched, or critically incomplete entry evidence is excluded with a frozen
reason. PnL, later news, and eventual autopsy labels are never exclusion inputs.

All observed candidate identities remain in the denominator. Reports expose
candidate, eligible, enrolled, excluded by reason, open, completed, autopsy
pending/failed/completed, and invalidated counts. Partial closes belong to the
same position/thesis lifecycle. A later independent position is a new trade even
when its symbol is the same. Default reports include every enrolled trade.

## Frozen metrics

Primary financial metrics are net PnL, return, net expectancy after fees, gross
expectancy, profit factor, maximum drawdown, average win/loss, turnover, fees,
exposure and trade count. Win rate is secondary. Open positions enter exposure
and account equity but not closed-trade expectancy.

Diagnostic metrics are process/outcome matrix, every versioned Experience label,
UNKNOWN rate, late-entry/false-breakout/systemic-move counts and rates by the
specified dimensions, and LIVE external coverage states. Multi-label rates use
completed autopsied trades as their stated denominator; overall trade accounting
always retains pending and failed autopsies.

Calendar comparators are cash/no-trade, BTC buy-and-hold, and equal-weight sealed
universe buy-and-hold over exactly the same seal-to-report interval. They are
references only and never mutate the Paper account. Monster return is always
shown with exposure and runtime LIVE coverage.

## Missing data and time

The immutable entry snapshot is strictly `as_of <= entry_time`. It uses
`MONSTER_KNOWN_AT_TIME`; later observations, corrections, Regime/Shock states,
candles, events and PnL cannot enter it. Missing evidence remains unavailable.
Configured source health is stored per trade. Healthy configured coverage with no
match is reported as `NO_RELEVANT_EVENT_FOUND_IN_CONFIGURED_COVERAGE`; incomplete
coverage never becomes “no external events existed”.

Open trades remain visible but are excluded from closed metrics. Autopsy failure
does not remove a trade and is retried deterministically. Integrity corruption
creates an immutable invalidation; the observation remains in accounting.

## Interim reporting and milestones

Milestones are exactly N=10, 30, 50 and 100 completed forward trades. Each is
created once and is only a reporting checkpoint. Every report is labelled
`INTERIM`, includes denominator/open/exclusion/coverage data, and uses these
descriptive warnings:

- N < 30: `VERY_SMALL_SAMPLE`;
- N=30–49: `EARLY_SAMPLE`;
- N=50–99: `INTERMEDIATE_SAMPLE`;
- N>=100: `FIRST_MEANINGFUL_FORWARD_COHORT`.

Collection is not stopped early because results look good or bad. Only frozen
operational conditions may pause it: financial reconciliation failure, corruption,
critical invariant failure, non-LIVE runtime, fail-closed Risk state, or a frozen
financial/source configuration mismatch. A new diagnostic/autopsy version is a
new append-only evidence revision and does not move a trade between financial
cohorts.

## Preregistered research hypotheses

- H1: `baseline-v1` may frequently receive the frozen `LATE_ENTRY` diagnostic.
- H2: `baseline-v1` may frequently receive the frozen `FALSE_BREAKOUT` diagnostic.
- H3: some symbol losses may coincide with `SYSTEMIC_MARKET_MOVE`.

Diagnostic outcomes remain `INSUFFICIENT_SAMPLE` until at least 30 completed and
successfully live-autopsied trades exist. Thereafter a registered label rate of
at least 50% is `SUPPORTS`, at most 20% is `DOES_NOT_SUPPORT`, and the interval
between is `MIXED`. H1/H2 use completed-and-autopsied trades; H3 uses losses in
that same fully autopsied cohort. These are descriptive decision rules, not
causal probabilities.

Milestone outcomes are only `supports`, `does_not_support`, `mixed`, or
`insufficient_sample`; no fake probability or “proved” wording is allowed. Phase
8.6 does not change any threshold or trading behavior after inspecting results.
