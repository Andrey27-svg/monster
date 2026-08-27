# Phase 9.5.1 report

## Verdict

`CODE_READY_MIGRATION_REQUIRED` and `SAFE_TO_RESUME_FORWARD=NO`.

Code head is `20260821_0025`. Migration 0025 is additive, downstream and not
applied. PostgreSQL was unreachable during final verification; the last confirmed
real DB revision before this phase was 0023. Production/Uvicorn was not started,
port 8000 remained unused, and no Python runtime was stopped.

## Findings

The current repository and all available saved artifacts contain no durable
evidence that authoritative N was ever 13. The observation is real as a report
from the operator, but its endpoint/cache/count semantics cannot be recovered.
Claiming duplicate rows, rollback, deletion or cache as root cause would be
speculation. Current immutable result evidence remains N=11, open=0,
eligible/enrolled/autopsied=11, invalidated=0.

Legacy forward rows are append-only but lacked event-level trial history and N
checkpoints. Migration 0025 adds five immutable research tables and the runtime
compatibility registry explicitly permits only 0024→0025 and composite
0023→0025 when all existing financial/active-forward fingerprints still match.
Unknown transitions and mismatched fingerprints remain fail-closed.

The forward collector now requires `CONSISTENT` ledger sequence, monotonic N and
exact ledger/result identities. Since the 11 verified rows have not been
explicitly bootstrapped into the new ledger, collection remains blocked by
design. No old result/autopsy/position is edited.

The 13.70% CLI and 29.643078% forward values use different durable evidence and
denominators; see `COVERAGE_METRICS.md`. Return unit ambiguity is fixed with
fraction/percent fields while retaining the legacy fraction alias.

The August 19 public historical replay detected BROAD UP at 14:57 and STRONG UP
at 15:06 UTC (8/12; estimated five-minute latency). Actual Scanner/baseline/Risk
timeline and what production saw cannot be proven without PostgreSQL. Previous
incident evidence says public market tasks were skipped by the shared financial
startup gate and the last confirmed closed candle was around 18:12:59.999Z;
therefore later Binance history was physically unavailable to that runtime.

### Incident timeline (evidence confidence)

| UTC | Fact | Confidence/source |
|---|---|---|
| 2026-08-19 14:57 | detector v1 first reaches BROAD UP, 7/12 | reproduced public closed candles |
| 2026-08-19 15:06 | detector v1 first reaches STRONG UP, 8/12 | reproduced public closed candles |
| approximately 15:00–16:16 | supplied 11-trade sample contains clustered entries/exits | user snapshot; exact per-stage audits unavailable |
| 2026-08-19 18:12:59.999 | last previously confirmed stored Binance closed candle | durable before-state report |
| after 18:13 | production visibility cannot be claimed; historical exchange movement is not runtime evidence | conservative inference from last candle |
| 2026-08-19 20:52 | detector v1 finds another STRONG UP transition, 9/12 | reproduced public closed candles; invisible to the stale runtime evidence |
| 2026-08-20 capture | clean restart, reconciliation CORRUPTED, RECOVERY_REQUIRED; Binance/Bybit attempts=0 | runtime before-state |

The exact WebSocket disconnect, runtime transition, Decision evaluation and
restart timestamps are `UNKNOWN_WITHOUT_POSTGRESQL`. The proved startup cause is
not a failed reconnect: financial reconciliation entered `RECOVERY_REQUIRED`,
then the old shared startup gate never created public market tasks. Attempts and
reconnects were therefore both zero.

Legacy process quality was UNKNOWN for 11/11 because any gap in the full
entry-to-post-exit window forced UNKNOWN. The new classifier uses frozen
entry-time evidence only. The 11 trades remain unclassified by the new version
until their stored snapshots can be read; no result is beautified.

Financial snapshot is unchanged: 11 trades, 5 wins, 6 losses, net
+2.5271928336 RUB, gross +4.7306106130 RUB, fees 2.2034177794 RUB,
PF approximately 1.814 and net expectancy approximately +0.2297 RUB/trade.
This is a preliminary diagnostic sample, not evidence of edge.

Last confirmed sealed identities (not re-read because PostgreSQL is stopped):

- experiment `865af814-d8c4-5024-8758-fc0c76d6b689`, state `COLLECTING`;
- experiment fingerprint `bc57bb214150cd7a5718ebe907150fe12e32eb606501bfbe669b42231ff89021`;
- baseline-v1 fingerprint `656b663e53a9dfa4041606648434aab1133168b0d83604cda0040cd229091445`;
- financial config fingerprint `a414e48889bcedb869566a997ce6e7843756852959fdcc706345757c55b4d59d`.

No code path in this phase updates the experiment, baseline, financial config,
Paper, Risk, positions or result rows. “Unchanged” is therefore a mutation-scope
claim plus last-confirmed evidence, not a fresh database observation.

## Interfaces and safety

Read-only commands: `integrity`, `pump`, `pump-history`, `missed`,
`decision-quality`, `forward-quality`, `coverage-explain`, `daily-report`.
Pump/missed/quality modules have no live execution, private API, LLM or GPU
dependency. Baseline, Scanner and Risk source hashes are regression-locked and
unchanged. Phase 8.6 identifiers/fingerprints are not mutated.

`LEGAL_REVIEW_REQUIRED=NO`: this remains internal deterministic analytics,
append-only audit and local read-only operation, with no public recommendation,
custody or real execution. This is not a compliance certification.

## Required activation sequence

1. Keep production stopped and back up PostgreSQL.
2. Verify real Alembic revision and active Phase 8.6/baseline/financial
   fingerprints.
3. Review then apply 0024 and 0025 as applicable.
4. Run an explicit read-only reconciliation of the 11 result identities, review
   it, then append the audited ledger bootstrap; do not auto-bootstrap.
5. Confirm authoritative N=11, result/ledger identity equality, checkpoint and
   `CONSISTENT` status.
6. Re-run the incident timeline and entry-snapshot classification from durable
   evidence.
7. Only then consider `SAFE_TO_RESUME_FORWARD`; this report does not grant it.
