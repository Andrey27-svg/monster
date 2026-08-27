# Forward trial integrity

Phase 9.5.1 introduces a second, explicit source of truth for forward sample size.
It is intentionally fail-closed and does not repair, delete, or rewrite Phase 8.6.

## Authoritative N

`authoritative_n = count distinct (enrollment_id, trade_id)` having an immutable
`TRADE_COMPLETED` event for the sealed experiment. Candidates, evaluations,
entry attempts, open positions, autopsies, replay trades and unrelated accounts
are excluded. `INVALIDATED` records a later interpretation but never deletes the
historical completed fact or decrements N.

Every ledger event contains event/experiment/enrollment/trade identity, event and
recording time, a per-experiment sequence, source, reason and canonical SHA-256
fingerprint. Corrections append `CORRECTED`; UPDATE and DELETE are rejected by
the PostgreSQL trigger created in migration 0025.

Each report exposes `authoritative_n`, `authoritative_n_computed_from`,
`ledger_last_sequence`, `ledger_fingerprint` and `integrity_status`. A durable N
checkpoint is appended only after sequence and result/ledger identity checks.
If current N is below the last checkpoint, the state is
`INTEGRITY_ERROR_N_REGRESSION`. Unknown/uninitialized ledger, missing migration,
sequence corruption and result/ledger mismatch all block the forward collector.
Public market observation is not coupled to this research gate.

## Existing Phase 8.6 evidence

The legacy `forward_trade_results` table is already immutable and unique by
enrollment, but it cannot prove that an earlier reported count never regressed:
there was no event-level completed ledger or durable report checkpoint. The
observed `N=13` cannot be substantiated from repository artifacts, saved CLI/API
outputs or attached historical prompts. Only the current N=11 fact set is known.
Therefore N=13 is classified `UNSUBSTANTIATED_OBSERVATION`, not silently blamed
on cache, duplicates, rollback or deletion.

Migration/DB access and an explicit forensic bootstrap from the 11 verified
immutable result identities are required before the ledger can become
`CONSISTENT`. Bootstrap must be audited and must not be automatic.

The two previously reported corrupted positions remain a separate financial
reconciliation issue. Their quantity/status/notional invariants must not be
auto-fixed. No available evidence links those position IDs to a disappeared
forward result, and PostgreSQL was unavailable during this investigation, so a
stronger conclusion would be invented.
