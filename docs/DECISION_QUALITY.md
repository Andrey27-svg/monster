# Decision and missed-opportunity quality

Outcome (`WIN/LOSS/FLAT`) and process quality are orthogonal. The versioned
`entry-process-quality-v1.0.0` classifier accepts a frozen entry evidence record
only: feature/scanner confirmation, baseline decision/reasons, regime/shock,
breadth/pump context when known, execution estimate, Risk/capacity, costs,
freshness and data quality. Its process input fingerprint is identical regardless
of the later outcome. Outcome is attached afterwards to form the process/outcome
matrix.

States are `GOOD_PROCESS`, `ACCEPTABLE_PROCESS`, `WEAK_PROCESS`, `BAD_PROCESS`
and `UNKNOWN`, with multi-label reasons including late/chased/overextended entry,
weak confirmation, regime mismatch, shock, insufficient reward after costs,
cost-destroyed edge and data-quality limitation. UNKNOWN is reserved for missing
critical entry-time evidence; it is not a generic losing-trade fallback.

The legacy 11/11 UNKNOWN root cause is architectural: the autopsy loader checks
unresolved gaps across the whole pre-entry through post-exit analysis window,
and the analyzer immediately maps any such gap to UNKNOWN. That lets
post-decision/outcome-window availability erase an otherwise frozen entry
assessment. Phase 9.5.1 creates a separate classifier with the entry snapshot as
the temporal firewall. Existing immutable autopsies are not rewritten.

Because PostgreSQL and the stored entry snapshots were unavailable during this
run, the 11 current trades are not assigned invented new labels. Their new
classification state is `ENTRY_SNAPSHOT_RECLASSIFICATION_REQUIRED`; all results
remain diagnostic and cannot tune baseline-v1.

The missed-opportunity framework is separate from N and classifies each
PumpEvent/asset trace as `TRADED`, `CORRECT_NO_TRADE`, `MISSED_BY_SCANNER`,
`MISSED_BY_BASELINE`, `BLOCKED_BY_RISK`, `BLOCKED_BY_DATA`,
`BLOCKED_BY_CAPACITY`, `DETECTED_TOO_LATE` or `UNKNOWN`. The trace preserves the
market event, Scanner visibility/score, baseline reason, Risk reason, capacity,
freshness, data quality and execution result. A missed opportunity never creates
a forward enrollment or increments N.

Structural baseline-v1 hypotheses, with no threshold changes: confirmation may
delay entries during fast expansion; RSI 52–72 may exclude already-extended
moves but can also lead to late accepted entries; volume/momentum/trend
confirmation, +1R partial/+2R full exit, 60m max hold and costs should be audited
on a preregistered larger sample. These are hypotheses, not recommendations.
