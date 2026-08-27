# Phase 9.0A.3 — Decision Funnel and Experiment Watchdog

## Scope and isolation

This layer is read-only. It does not tune `baseline-v1`, schedule market scans,
invoke Decision/Risk/Paper, enroll trades, call an external model, or change the
sealed Phase 8.6 experiment. Funnel failure returns explicit diagnostic warnings;
it is never an input to a financial decision.

No telemetry table or Alembic migration is added. The implementation reads only
indexed scalar columns from the existing immutable `decision_audits` and
`decision_audit_outcomes`, plus existing Phase 8.6 enrollments/results. Compact
market payloads are not decompressed. Persistent storage overhead is therefore
zero bytes/day; normal PostgreSQL query/page-cache overhead is transient only.

## Exact funnel semantics

| Stage | Exact persisted evidence |
|---|---|
| Market evaluation | One normalized market input embedded in an immutable Decision audit. It does not count unrelated `/market/features` reads. |
| Scanner evaluation | The immutable `ScanResult` embedded in the same Decision audit. It does not count ad-hoc `/scanner` API reads. |
| Scanner interesting/high attention | Decision reason `scanner_candidate`, emitted only when the existing scan state is `INTERESTING` or `HIGH_ATTENTION`. |
| Decision evaluation | One account-scoped `decision_audits` row. |
| OPEN_LONG candidate | Decision action `OPEN_LONG`. |
| Risk evaluation | A linked audit outcome with a non-null existing Risk status. |
| Risk approved/reduced/rejected | Existing `APPROVED`, `REDUCED`, or `REJECTED`; no remapping of financial criteria. |
| Paper order attempt | `OPEN_LONG` with Risk `APPROVED`/`REDUCED`, meaning execution was reached. |
| Paper opened | `OPEN_LONG` with an existing Paper transaction linkage. |
| Forward eligible | Existing Phase 8.6 enrollment with `eligible=true`. |
| Forward enrolled | Same eligible sealed-cohort enrollment. Excluded candidate records are not claimed as enrolled. |
| Completed | Existing immutable `forward_trade_results` row, bucketed by exit time. |

Windows are `current_session`, `last_1h`, `last_6h`, and `last_24h`. The query is
bounded by the earliest required start. Missing session boundaries or unavailable
repositories return `NOT_AVAILABLE`, never inferred values.

## Rejection reasons and near misses

Reason counters use only the reason codes already emitted by `baseline-v1`:
feature unavailable/stale, scanner unavailable/below entry state, market stale,
momentum/trend/volume/volatility/RSI/entry-structure failures, insufficient
confirmations, invalid stop, and final-step no-entry. Existing Risk rejection and
execution failure are reported at their downstream stages. A decision may have
more than one reason, so reason percentages use total Decision evaluations as the
denominator and may sum above 100 percent.

For `baseline-v1`, a diagnostic near miss is exactly four of the six existing
positive confirmations on a `scanner_candidate` that is not `OPEN_LONG`. Three of
six is not near. The production threshold remains five of six, with the existing
mandatory momentum/trend/valid-stop checks unchanged. Near misses never reach
Risk, Paper, or Phase 8.6 enrollment.

## Watchdog verdicts

- `PIPELINE_ACTIVE`: dependencies are healthy and Decision was audited within
  five minutes. Zero candidates becomes diagnosis `NO_ENTRY_CONDITIONS`, not a
  stall.
- `PIPELINE_IDLE_EXPECTED`: no Decision yet while still within the five-minute
  startup grace period.
- `PIPELINE_STALLED`: healthy upstream analytics but Decision is stale/missing
  after grace, Scanner is unavailable, or the live Decision coordinator is not
  wired.
- `DEGRADED`: runtime/DB/market/candles/features/experiment state has a blocking
  failure.
- `INSUFFICIENT_DATA`: durable diagnostic or health evidence is incomplete.

Risk is legitimately `IDLE` when there is no `OPEN_LONG` candidate. External
Intelligence and shadow Regime warnings do not independently redefine financial
readiness.

## Operator commands

```powershell
.\monster.cmd funnel
.\monster.cmd funnel --window last_24h
.\monster.cmd funnel --window current_session --json
.\monster.cmd watchdog
.\monster.cmd watchdog --json
```

Both commands use GET-only endpoints. The JSON form is machine-readable. No CLI
mutation command exists.

## Temporal integrity and limitations

Pre-decision reason counts come only from the immutable input/reason record that
existed at evaluation time. Future PnL, MAE/MFE, autopsy, later news, and agent
outputs are never joined into rejection or near-miss logic. This preserves
`temporal-integrity-v1`.

The current production lifespan has Feature and Scanner services plus the
deterministic Decision implementation used by replay/tests, but it does not wire a
periodic live Decision coordinator. The watchdog reports that technical fact; this
phase intentionally does not add the coordinator because doing so would activate
new financial behavior during the sealed Phase 8.6 experiment.
