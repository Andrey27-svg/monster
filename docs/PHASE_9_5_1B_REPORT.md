# Phase 9.5.1B — Decimal quantization and financial reconciliation repair

## Scope and safety

This is offline maintenance only. It does not start Monster, Uvicorn, forward
collection, Decision, Risk, private APIs, or live execution. It does not alter
baseline-v1, the Phase 8.6 experiment, strategy rules, or financial settings.
Alembic remains `20260821_0025`; no migration is introduced.

## Root cause and first bad boundary

The exact cause is independent PostgreSQL `NUMERIC(38,18)` rounding of a
scale-19 half quantity. The first bad boundary was the legacy
`SQLAlchemyPaperRepository.execute_close` persistence path: the calculated exit
quantity and `position.quantity - exit` were stored independently without one
common pre-persistence accounting quantization policy. Both rounded upward at a
decimal tie. Two stored halves consequently exceeded the stored entry by
`1E-18`.

The repair introduces `monster.financial.decimal_policy`, prevents new writes
outside the accounting quantum, floors calculated partial quantities, uses exact
stored remainder for full close, canonicalizes exact zero on state/reload, and
gives reconciliation an instrument-aware, mathematically bounded classifier.

## Historical repair design

Only these approved identities may be applied:

- SOL/USDT `00fd18ac-cab3-4847-b093-b323b1698b63`;
- BTC/USDT `a45a9b5b-dffc-409c-a0b6-052700751802`.

The scan is global and read-only, but new findings are report-only. Since both
materialized positions are already closed with numeric quantity zero, the
expected number of changed financial rows is zero. Apply records two append-only,
idempotent audit events and preserves the original transaction evidence.

Dry-run classified 11 of 13 positions as `EXACT_ZERO` and exactly the two
approved positions as `VALID_QUANTIZED_ZERO`. There were no closed/nonzero,
negative, status/quantity mismatch, or additional report-only cases.

Controlled apply appended two audit events and changed zero financial rows. A
second apply appended zero events and reported `idempotent_noop=true`. Final
read-only reconciliation is `CONSISTENT`, with no conflicts and no invariant
failures.

## Final financial and integrity proof

Before and after apply are identical:

- cash and book equity: `1002.220909830455482666 RUB`;
- realized PnL: `4.624221220467071630 RUB`;
- fees: `2.403311390015064356 RUB`;
- turnover: `2203.417779407635047616272000 RUB`;
- authoritative forward N: `11`; historical N=13 remains `UNVERIFIED`;
- ledger sequence/fingerprint: `44` /
  `2960e1ec8e51dea090b5ab04e34e860ada72fb1873e354ed498f46e43aeaea9e`;
- experiment fingerprint:
  `bc57bb214150cd7a5718ebe907150fe12e32eb606501bfbe669b42231ff89021`;
- baseline fingerprint:
  `656b663e53a9dfa4041606648434aab1133168b0d83604cda0040cd229091445`;
- financial-config fingerprint:
  `a414e48889bcedb869566a997ce6e7843756852959fdcc706345757c55b4d59d`;
- financial-row fingerprint:
  `c42a3a12ee7f6cfe4ebdac0c0fa15d05a491f1ae3c25b814173ca61433dc4cbc`.

The final forward-integrity dry-run found 11 results, 11 enrollment identities,
11 trade identities, 44 ledger events, no duplicates/orphans/missing/linkage
errors, contiguous sequence, identity equality, zero planned events, and status
`CONSISTENT`. Phase 8.6 remains `COLLECTING` with 11 enrollments and 11 results.

Verification: 43/43 focused Phase 9.5.1B tests and 1,197/1,197 full-suite tests
pass. `compileall` passes. Alembic code/database head is `20260821_0025`.
Monster/Uvicorn were not launched; port 8000 and Python process counts remained
zero. No forward collection, private API, live execution, or 30-day replay was
started. With all final gates satisfied, `SAFE_TO_RESUME_FORWARD=YES`; resuming
is an explicit later operator action and was not performed here.

## Files

- `src/monster/financial/decimal_policy.py`: versioned domain and residual policy;
- `src/monster/financial/instrument_metadata.py`: versioned public venue metadata;
- `src/monster/financial/repair.py`: pure scoped repair planning/audit event;
- `src/monster/paper/execution.py`: pre-persistence normalization;
- `src/monster/paper/repository.py` and `src/monster/storage/paper.py`: defensive
  repository/state invariants;
- `src/monster/runtime/reconciliation.py`: strict classification semantics;
- `src/monster/universe/provider.py`: retained public instrument filters;
- `scripts/repair_financial_quantization.py`: explicit dry-run/apply maintenance;
- `tests/phase9_5_1b/`: boundary, property-style, BTC/SOL, repair, scope and
  idempotency regressions.
