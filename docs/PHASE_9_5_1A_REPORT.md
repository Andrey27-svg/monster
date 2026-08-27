# Phase 9.5.1A — Integrity recovery and ledger bootstrap completion

## Verdict

`INTEGRITY_BOOTSTRAP_COMPLETE_FINANCIAL_RECONCILIATION_BLOCKED`.

The verified historical sample is now represented by an append-only Forward
Trial Ledger and its authoritative N is 11. Ledger/result identity equality and
monotonicity are consistent. `SAFE_TO_RESUME_FORWARD=NO`, however, because the
unchanged Paper reconciliation remains fail-closed `CORRUPTED` for two
1e-18 quantity residuals. Production, Uvicorn, Decision and forward collection
were not started.

## Database and backup

- Alembic code head and PostgreSQL current revision: `20260821_0025`.
- No Phase 9.5.1A migration was created.
- `backups/monster_before_0024_0025.dump` exists, size 1,054,695,451 bytes.
- SHA-256: `5B9A7A6D39EC8254F695FF443444E8D0A3CDF9112A06D2E0878569E10DDEF4F3`.
- The backup itself was not changed and no replacement dump was made.

## Audited bootstrap

The explicit maintenance entry point is
`scripts/bootstrap_forward_integrity.py`. Dry-run is the default. Apply requires
both `--apply` and
`--confirm APPLY_VERIFIED_FORWARD_LEDGER_BOOTSTRAP`; it also refuses to apply if
localhost port 8000 is listening. Nothing invokes it at application startup.

Source of truth is exact `ForwardTradeEnrollment` + `ForwardTradeResult`
identity/linkage, plus a durable `ForwardAutopsyLink` where present. The
workflow gates DB revision, experiment/baseline/financial fingerprints,
duplicates, orphan/missing/linkage/exclusion errors, ledger conflicts and
sequence validity. It never reconstructs identity from symbol/time and never
invents candidate, entry or position events.

Initial dry-run read 11 results, 11 unique enrollment identities and 11 unique
trade identities, with no duplicate/orphan/missing/linkage/exclusion error.
Ledger before apply contained zero events. It planned 44 events: for each of the
11 trades, proven `EXIT_FILLED`, `TRADE_COMPLETED`, `AUTOPSY_STARTED` and
`AUTOPSY_COMPLETED`. Historical `event_time` was preserved; `recorded_at` is the
bootstrap time; source is `FORWARD_INTEGRITY_BOOTSTRAP_VERIFIED_DB`.

The explicit apply appended 44 events, sequence 1..44. Result:

- authoritative N: 11;
- distinct completed-event duplicates: 0;
- invalidations: 0;
- result/ledger identity sets: equal;
- sequence: contiguous;
- status: `CONSISTENT`;
- research fail-closed: false;
- ledger fingerprint:
  `2960e1ec8e51dea090b5ab04e34e860ada72fb1873e354ed498f46e43aeaea9e`;
- source financial-evidence fingerprint before/after:
  `faff471d58e886c5a20732416c1faa6dbf0e6b8df8fbb5179b2220d8820a7a28`.

Checkpoint `798af727-d627-5383-b9d1-7d99586d5745` records N=11, sequence=44,
the ledger fingerprint and reason `BOOTSTRAP_VERIFIED`. A second dry-run planned
zero events. A second explicit apply performed zero writes, did not create a
checkpoint, and left N, sequence and fingerprint unchanged. Future N below 11
is therefore an integrity regression. The historical N=13 claim remains
`UNVERIFIED`; it was not fabricated into the ledger.

## Decision-quality diagnostic

`scripts/audit_forward_decision_quality.py` is read-only with respect to the
database and emits a local JSON artifact. Reclassification was attempted for all
11 results. All 11 have frozen entry snapshots, but none has enough frozen
entry-time evidence for a defensible process grade: the old snapshots do not
store named scanner confirmations and do not prove entry market freshness.

Counts: GOOD 0, ACCEPTABLE 0, WEAK 0, BAD 0, UNKNOWN 11. Every UNKNOWN has exact
reason codes `DATA_QUALITY_LIMITATION`,
`SCANNER_CONFIRMATIONS_NOT_FROZEN`, and
`ENTRY_MARKET_FRESHNESS_NOT_PROVEN`. Outcome was used only for the separate
outcome fingerprint/matrix; post-exit gaps were not used. Process fingerprints
are independent of outcome. Source trades/results were not modified. Detailed
per-trade rows are in
`artifacts/phase9_5_1a/decision_quality_audit.json`.

## Coverage semantics

The earlier discrepancy is exactly recoverable for the same interval
2026-08-11 14:38:06.161200Z through 2026-08-20 18:20:43.161200Z
(790,957 calendar seconds):

| Metric | Numerator | Denominator | Value | Durable source |
|---|---:|---:|---:|---|
| Recorded runtime LIVE | 108,334 s | 790,957 s | 13.6966% (CLI 13.70%) | `runtime_sessions` + `runtime_transition_events` |
| Forward experiment audit LIVE | 234,464 s | 790,957 s | 29.643078% | forward `RUNTIME_LIVE_STARTED/OFFLINE_STARTED` audit events |

Both ratios are arithmetically correct, but they are not interchangeable: they
use the same calendar denominator and different event-stream numerators. Neither
means exchange-history coverage. The CLI/API formula models and renderer expose
metric name, numerator, denominator, formula, states, window, scope and caveat.
The forward stream contains 64 LIVE-start and 96 OFFLINE-start records in the
window; its 64 reconstructed LIVE intervals do not overlap, so 234,464 is not a
double-count artifact. It is the broader coordinator-observed runtime history,
whereas 108,334 is the conservative duration supported by detailed runtime
session/transition telemetry.
Because Uvicorn was intentionally stopped, `monster.cmd coverage-explain`
cannot call its API route; the renderer/formulas were verified offline by a
regression test. Read-only `monster.cmd coverage --window all` successfully used
its local PostgreSQL fallback.

## Corrupted-position audit

No repair or financial write was performed. Read-only reconciliation still
returns `CORRUPTED`, no Risk conflicts, and exactly six projection invariant
failures (quantity/status/notional for each position):

| Position / trade | Symbol | Actual projection | Exact transaction reconstruction | Likely incident time |
|---|---|---|---|---|
| `00fd18ac-cab3-4847-b093-b323b1698b63` | SOL/USDT | 0, closed, notional 0 | -1e-18 after two half closes | final close 2026-08-19 15:39:16.462444Z |
| `a45a9b5b-dffc-409c-a0b6-052700751802` | BTC/USDT | 0, closed, notional 0 | -1e-18 after two half closes | final close 2026-08-19 16:31:43.611164Z |

The strict rule reconstructs `opening quantity - sum(closes)` with exact Decimal
equality. Each pair of stored half-close quantities exceeds its stored opening
quantity by one 18-decimal quantum, producing an impossible negative remainder;
this then also disagrees with closed status and zero notional. Realized PnL and
fees match exactly. The account cash, fee and realized-PnL transaction chains
also pass; affected rows have zero current quantity/notional, so they do not add
current equity exposure. Evidence therefore points to deterministic decimal
quantization/rounding, not a lost transaction or an old crash/restart. Crash
causality is not supported by durable evidence.

Both position IDs are also trade IDs of valid Phase 8.6 enrollment/result rows.
Their immutable result net PnL matches Paper realized PnL less fees, and their
exact identities are present in the new ledger. Relation to N is classified
`RELATED` by identity, but the projection mismatch is not causal to N: it does
not create, remove or duplicate either completed identity. The financial block
must nevertheless remain fail-closed until separately reviewed.

## Fingerprints and safety

- baseline-v1: `656b663e53a9dfa4041606648434aab1133168b0d83604cda0040cd229091445`;
- financial config: `a414e48889bcedb869566a997ce6e7843756852959fdcc706345757c55b4d59d`;
- Phase 8.6 experiment: `bc57bb214150cd7a5718ebe907150fe12e32eb606501bfbe669b42231ff89021`.

All match the preregistered expected values. No Uvicorn/Python process was
launched, port 8000 remained unused, and no forward/Decision/trading path was
activated.

## Files and evidence

- `src/monster/integrity/bootstrap.py`: gated plan/apply workflow;
- `src/monster/integrity/service.py`: reusable event/checkpoint construction;
- `scripts/bootstrap_forward_integrity.py`: explicit maintenance command;
- `scripts/audit_forward_decision_quality.py`: entry-only diagnostic;
- `scripts/audit_phase9_5_1a.py`: read-only coverage/position forensics;
- `src/monster/decision_quality/models.py` and `classifier.py`: separate
  process/outcome fingerprints and exact entry-evidence limitation reasons;
- `tests/phase9_5_1a/`: bootstrap, safety, reporting and forensic regressions;
- `artifacts/phase9_5_1a/`: dry-run, apply, idempotency, quality and forensic
  evidence.

Verification completed with 40 focused Phase 9.5.1A cases and 1,154/1,154 full
suite tests passing. `python -m compileall -q src tests scripts migrations`
passed. The only test warning is the existing Starlette `httpx`/TestClient
deprecation notice. Final safety recheck found zero port-8000 listeners and zero
Python/Pythonw processes.
