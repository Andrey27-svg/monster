# Financial reconciliation

Financial reconciliation rebuilds Paper state from immutable fills and compares
it with materialized account and position state. It remains fail-closed for
cash-chain ambiguity, duplicate identities, money mismatch, missing/invented
positions, Risk conflicts, unknown metadata, off-domain quantity, or material
oversell.

## Quantity semantics

Phase 9.5.1B distinguishes a proven storage quantization residual from a
material financial mismatch. The shared versioned policy returns one of:

- `EXACT_ZERO`;
- `VALID_QUANTIZED_ZERO`;
- `VALID_POSITIVE_REMAINDER`;
- `INVALID_NEGATIVE_REMAINDER`;
- `INVALID_OFF_STEP_QUANTITY`;
- `UNKNOWN_METADATA`.

Only `EXACT_ZERO`, a rigorously bounded `VALID_QUANTIZED_ZERO`, and a valid
positive remainder can participate in reconstructed state. The policy uses the
database scale, number of independently persisted terms, instrument lot step,
full-close evidence, and a half-kopeck materiality guard. It does not use a
global tolerance.

For the two Phase 9.5.1B positions, the stored materialized quantity is already
zero and every money chain matches. The repair therefore does not update a
financial row. It adds explicit append-only approval evidence while the new
reconciler interprets the exact `-1E-18` reconstruction as a proven storage
partition residual. This preserves the historical fills and their original
values.

## Controlled maintenance

The maintenance entry point is:

```powershell
.venv\Scripts\python.exe scripts\repair_financial_quantization.py
```

Dry-run is the default and writes a JSON export of affected rows, transactions,
arithmetic traces, database precision, scan counts, before/after fingerprints,
and a read-only reconciliation preview. Apply requires `--apply` plus both exact
`--confirm-position-id` values. It refuses apply while port 8000 is occupied,
and it is never called during startup.

Apply can append only idempotent `FINANCIAL_QUANTITY_NORMALIZATION` recovery
events. It cannot update positions, fills, account money, forward results, or
the ledger. A second apply is a no-op by deterministic event key. Unexpected
money, N, fingerprint, or reconciliation drift raises an error after verification.

## Database precision audit

All inspected financial numeric columns in `paper_accounts`, `paper_positions`,
and `paper_transactions` are `NUMERIC(38,18)`, including quantities, prices,
fees, PnL, notionals and balances. `status` is character data. Scale 18 is
sufficient; the defect was an application boundary that let a scale-19 partition
be independently rounded twice. No schema migration is justified.

The application must normalize calculated quantities before persistence and
use the exact stored remaining quantity for a full close. Price and RUB money
rules remain separate; this repair does not re-quantize historical money.

