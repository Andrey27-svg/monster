# Phase 7.6 — Durable offline runtime

## Scope and invariant

Phase 7.6 adds local crash/restart durability, financial reconciliation, bounded
public candle recovery, provenance, runtime status and verified backup. It does
not change `baseline-v1`, Features, Scanner weights, Risk percentages, stops,
targets, execution costs or financial strategy behavior. It adds no private API,
real order, futures, leverage, margin, News, LLM, agent or Phase 8 component. No
new 12×30d trading replay was run.

## Implemented components

- `src/monster/runtime/models.py`: explicit lifecycle, recovery plan, coverage,
  provenance, status and reconciliation models.
- `runtime/service.py`: durable session lifecycle, clean/hard-kill distinction,
  compatibility checks and new-risk gate.
- `runtime/reconciliation.py`: deterministic ledger/position/Risk evidence check
  and idempotent recovery of proven crash windows.
- `runtime/market.py`: per-source planner, resource preflight, sequential resumable
  backfill, boundary/order/duplicate validation and mutation rejection.
- `runtime/catchup.py`: bounded market-only Features/Regime/Shock reconstruction
  with zero Paper/Decision calls.
- `storage/runtime.py` and Alembic `20260811_0016`: compact sessions, append-only
  transitions/recovery/provenance and durable source cursors.
- `/runtime/status`, `/runtime/recovery` and a read-only CLI.
- `scripts/local_backup.py`: compressed dump, checksum, metadata, verification,
  isolated restore smoke and bounded retention.

Full contracts are in [RUNTIME_RECOVERY.md](RUNTIME_RECOVERY.md) and
[LOCAL_BACKUP.md](LOCAL_BACKUP.md).

## Validation scope

Synthetic tests cover clean/unclean restart, compatibility mismatch, idempotent
reconciliation, cash corruption, 1h/8h/1d/7d/30d planning,
reversed/duplicate/boundary/conflicting REST data, rate limiting, worker bounds,
checksum and retention. Final pytest, compile, Alembic, live restart/backfill and
backup/restore results are recorded in the delivery report.

## Final validation (2026-08-11 UTC)

- Full suite: 350 passed (321 pre-7.6 regressions + 29 Phase 7.6 tests).
- `compileall`: PASS for `src`, `tests`, `migrations`, `scripts`.
- Alembic: `20260811_0016 (head)`; autogenerate check reports no operations.
- Real hard-kill resume: `UNCLEAN_RECOVERY`, financial reconciliation
  `CONSISTENT`, 33/33 missed candles recovered, zero conflict/retry/rate-limit.
- Final clean restart: 180/180 source gaps (Binance 84, Bybit 96) recovered in
  24.486 s; bounded historical cross-exchange plus market-only
  Features/Regime/Shock catch-up `COMPLETE`; time-to-LIVE 29.010 s;
  `/ready=true`, 12 feature snapshots, both venues connected, no critical gap.
- Resource sample: one worker, peak process RSS 99,409,920 bytes, free memory
  4,926,312,448 bytes, free disk 39,356,534,784 bytes, measured disk delta
  1,581,056 bytes.
- Backup: 914,697,715-byte custom archive, SHA-256
  `b76416da2aefd7d52d85f9bfa21dceb073d01a10a822e0607d821ff6bb2f02db`,
  208 parsed archive entries.
- Isolated restore: PASS at Alembic `0016`; all important row counts matched;
  validated temporary database was removed and active `monster` was untouched.
- Live Paper account reconciliation: start RUB 1,000; cash RUB
  999.693716996825367317; realized PnL RUB -0.106389392567199182; fees RUB
  0.199893610607432800; two closed positions, no open position/reservation.

## Known limitations

Historical full order books and arbitrary raw trades are not recoverable. Paper
stops do not execute while the process is offline and are not fabricated at
restart. Bybit is shadow-only. Backup requires local Docker PostgreSQL. Local PC
runtime is not a substitute for a 24/7 server.
