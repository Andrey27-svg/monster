# Monster Experiment Protocol

Status: mandatory research policy from Phase 7.5. This protocol governs every
future strategy comparison; Phase 7.5 itself does not tune `baseline-v1`.

## Dataset roles

| Role | Permitted use | Forbidden use |
|---|---|---|
| TRAIN | Fit parameters and generate hypotheses | Claim final generalization |
| VALIDATION | Select among hypotheses created on TRAIN | Repeatedly redesign after inspecting TEST |
| TEST | One independent evaluation of a frozen candidate | Parameter tuning or candidate search |
| HOLDOUT | One pre-registered final examination | Any access before candidate/config freeze |

`Unseen` means the outcome has not been inspected by the strategy author or an
automated optimizer. Once HOLDOUT is revealed, it becomes seen data forever and
must never be called HOLDOUT again. Repeated TEST inspection similarly converts
TEST into de-facto validation and requires a new independent TEST period.

## Mandatory run contract

Before a TEST/HOLDOUT run record: hypothesis, strategy/config fingerprints,
dataset interval and role, symbols and source manifest, metrics, acceptance and
rejection thresholds, seed, execution assumptions, maximum attempts and the
decision rule. After the freeze, only defect fixes that invalidate the run may
change code; the old result remains in audit and the evaluation is re-registered.

Every result must retain dataset/config/code identities, exact temporal bounds,
warmup policy, missing ranges, integrity disposition and whether a human saw the
result. Period overlap is rejected. `close_time <= as_of` is mandatory at every
step; a prefetched future row is not an available observation.

## Bias and leakage controls

- Survivorship bias (testing only assets that survived until today): preserve the
  contemporaneous universe or disclose the curated-universe limitation.
- Look-ahead bias (using information not available at T): enforce the simulation
  clock and test future-candle mutation invariance.
- Selection bias (choosing unusually convenient periods): pre-register periods
  and report all attempted periods, including failures.
- Repeated holdout inspection: keep an access log and retire the holdout after
  first reveal.
- Data mutation: require content manifests and re-scan fingerprints after use.
- Cross-exchange asymmetry: report per-venue coverage; never invent missing
  liquidity, spreads or agreement.

## Metric and reward-gaming controls

No single metric is an objective. Net PnL after fees, drawdown, expectancy,
exposure, turnover, trade count, tail loss and integrity status are reported
together. Win rate cannot dominate: `99 × +1` and `1 × -200` is economically
negative. Open unrealized losses remain in equity and drawdown. Zero trades do
not automatically beat a valid active strategy. A strategy may not terminate an
evaluation early to avoid a bad suffix, increase turnover to game a metric, hide
losses by never closing, or choose one lucky trade.

Any future population/evolution layer must use minimum activity and coverage
gates, explicit tail-risk constraints, net-after-fee accounting and integrity
disqualification before fitness ranking. Phase 7.5 implements threat tests only;
it does not implement evolution or change the fitness objective.

## Failure and publication policy

All attempts are counted. Failed, degraded and disqualified runs remain visible.
Reports distinguish exploratory evidence from confirmatory TEST/HOLDOUT evidence.
Retrospective overlays are descriptive, not causal. A defect record retains its
original failure fingerprint, fix version and successful regression rerun.

## Phase 8.6 forward role

`forward-evaluation-v1` is a separate preregistered observational role. It is not
TRAIN, VALIDATION, TEST or HOLDOUT and must not be renamed to one of them after
results are visible. Only genuinely new live Paper entries at or after `sealed_at`
can enter its financial cohort. Replay/synthetic/manual-test examples exercise
software invariants only and are excluded from forward financial claims.

The denominator, metrics, N=10/30/50/100 milestones and H1/H2/H3 are frozen in
`FORWARD_EVALUATION_PROTOCOL.md`. Collection does not stop because interim PnL is
attractive or unattractive. Diagnostic revisions may add downstream evidence but
cannot rewrite eligibility, financial outcomes or the strategy configuration.
