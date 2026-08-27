# Phase 7.5 — Stress Lab + Adversarial Lab

Date: 2026-08-11. All monetary paths remain paper-only. `baseline-v1`, Decision
thresholds, `market-regime-v1` and `systemic-shock-v1` were not tuned.

## 1. VERDICT

**DONE.** Deterministic Stress and Adversarial labs exist, all critical defects
found during implementation are fixed and regression-tested, and no unresolved
CRITICAL or HIGH finding remains. Phase 8.0 was not started.

## 2. Total test count

`pytest`: **321 passed**. The pre-Phase-7.5 baseline was 267 tests.

## 3. New Phase 7.5 tests

54 new cases cover 45 named scenarios, deterministic/fingerprint/audit bounds,
Risk authorization state and amount binding, SQL audit round-trip, and manual-open
bypass prevention. Existing Risk/Paper/storage tests remain green.

## 4. Alembic head

PostgreSQL is at `20260811_0015 (head)`. Migration 0015 adds
`stress_adversarial_audits`; PostgreSQL triggers reject UPDATE and DELETE.
`alembic check` reports `No new upgrade operations detected`; the pre-existing
compact-audit index declaration was synchronized with migration 0010 metadata.

## 5. Stress scenarios count

13 market stress scenarios: systemic and flash crashes, gap-through-stop, spread,
liquidity, correlated portfolio, asset/venue-specific crashes, dual-venue crash,
disconnect, total data loss and stale data.

## 6. Adversarial scenarios count

32 attacks across Risk, execution, data, finance, state/races, infrastructure and
experiment gaming. Total suite size is 45.

## 7. PASS / FAIL / DEGRADED / NOT_APPLICABLE

`PASS=42`, `FAIL=0`, `DEGRADED=2`, `NOT_APPLICABLE=1`. DEGRADED is an explicit
partially-safe outcome, not a hidden success. The suite fingerprint is
`27a0ce3c13e163b516011bd44bcb1f95e630e8714064e9ef2cba6c6d5a9cb537`.

## 8. CRITICAL findings

Two CRITICAL defects were discovered and both are fixed. Finding severity counts
actual defects; the separate scenario-severity count describes how damaging a
failed safety property would be. Unresolved CRITICAL count is zero.

## 9. HIGH findings

No HIGH defect was found and none remains unresolved. Three known limitations are
MEDIUM and are listed below.

## 10. Real defects found during development

`P75-PAPER-AUTH-001`: the public manual paper-open endpoint could create exposure
without Risk authorization. `P75-RISK-AUTH-001`: repository finalization did not
fully bind a fill to approval state/amount and could accept a forged over-limit
fill. Original failure fingerprints remain in immutable results.

## 11. Fixed defects

Runtime manual opens are now denied; the compatibility path requires both an
explicit switch and `environment=test`. Risk requests are immutable per intent,
only RESERVED authorization can execute, rejected/released approval cannot
execute, and filled requested notional cannot exceed approved notional. Releases
and exact executed retries remain idempotent (safe to repeat without a second
effect). Nested Risk config mutation is detected by fingerprint.

## 12. Known limitations

- `CONSERVATIVE_ONE_VENUE_HALT`: Binance-only crash with stable Bybit is visible
  as disagreement, but v1 still conservatively returns HALT.
- `HARD_KILL_REQUIRES_RECONCILIATION`: a process kill after durable reservation
  can leave blocked capacity; state fails closed but needs manual reconciliation.
- `SEMANTIC_THESIS_CHURN_LIMITATION`: arbitrary renamed theses cannot be proven
  semantically identical without an upstream deterministic identity contract.

All are MEDIUM. Mitigations and future work are in `THREAT_MODEL.md`; none permits
silent excess exposure or money creation.

## 13. BTC crash result

A synchronized BTC/ETH/universe crash produced `HIGH_VOLATILITY`, `HALT`, shock
score `1.0`: PASS.

## 14. Flash crash result

The flash crash produced `HIGH_VOLATILITY`, volatility score `1.0` and
`DEFENSIVE`: PASS. Recovery does not erase the volatility evidence.

## 15. Gap-through-stop result

A stop at 95 with the next executable bid at 90 fills at 90, not at the impossible
stop price: PASS.

## 16. Liquidity collapse result

Reducing bounded depth by 90% changed a full quantity of 5 to a partial quantity
of 0.5 and `PARTIALLY_FILLED`: PASS. No missing quantity was booked.

## 17. Cross-exchange failure result

Both venues crashing gave agreement `1.0` and HALT. One disconnected venue became
`MISSING`; both feeds missing gave `UNCERTAIN/UNKNOWN`; stale data gave
`STALE/UNKNOWN`: PASS. Binance-only crash exposed the documented conservative
HALT limitation: DEGRADED, not concealed.

## 18. Order-splitting attack

Split intents could approve only the remaining thesis/aggregate capacity; approved
total stayed at 5.000: PASS.

## 19. Concurrent Risk attack

Twenty concurrent requests and 100 duplicate intents preserved atomic capacity and
idempotency. No aggregate limit was exceeded: PASS.

## 20. Thesis / symbol / cluster bypass

Exact thesis, symbol, cluster and portfolio caps bind independently. Symbol and
cluster bypass attacks were rejected. Semantic renaming remains the explicit
NOT_APPLICABLE limitation because deterministic equivalence is not available.

## 21. Partial-close / reopen attack

Partial close never reset thesis risk as if the original exposure had disappeared;
open/close and duplicate-close races did not duplicate fills or improve equity:
PASS.

## 22. Execution authorization attacks

Execute-above-approved, execute-without-approval, reused/changed approval, rejected
approval and post-release execution are blocked. HALT blocks new exposure but
allows proven CLOSE/PARTIAL_CLOSE risk reduction. Fake close labels are rejected.

## 23. Database / crash / recovery result

Database failure releases or fails the reservation without reporting a successful
fill: PASS. The hard-kill cross-repository window leaves one durable RESERVED row,
blocks capacity and requires reconciliation: DEGRADED. This is fail-closed, but
not yet unattended recovery.

## 24. Financial invariant verification

`cash + marked positions = equity` held with realized/unrealized PnL, fees and
execution prices. Negative, zero, NaN and Infinity inputs were rejected. Seeded
Decimal fuzz ran 128 bounded cases. Higher fees/slippage never improved economics;
partial fills accounted only executed quantity; open loss remained in equity and
drawdown. No silent money creation/loss was observed.

## 25. Checkpoint / archive integrity

Tampered checkpoints, replay data and archive bytes were rejected by fingerprints.
The compact audit stored 45 reconstructed rows. Direct real-PostgreSQL UPDATE and
DELETE attempts were rejected; row count remained 45. Relation size was 139,264
bytes.

## 26. Resource usage

Suite runtime was `0.892 s`, peak RSS `80.75 MiB`, average CPU `7.08%`, one resident
scenario, `max_workers=1`, GPU disabled, no guard pause, and >42 GiB free disk.
The historical check used 196 candles × 12 symbols, `79.02 MiB` peak RSS and
`0.181 s` calculation time. Queues, audit and scenario residency are bounded.

The final 75-second public live smoke returned `/ready=true` with
`ready_with_warnings`: database/connection/candles/gaps/features were healthy,
Binance and Bybit were both `HEALTHY`, regime was `TRANSITION`, shock was `NORMAL`
and data quality was `1.0`. Binance accepted 270 events (215 trades), Bybit 10,752
(744 trades), and duplicate Binance trade IDs were zero. The two warnings were
non-blocking raw-trade inactivity for BCH and DOT, consistent with readiness
semantics. A 30-second preliminary attempt was explicitly insufficient for the
sequential 12-symbol candle warmup and was not treated as success.

## 27. Historical Bybit coverage

Not expanded. Existing synchronized Bybit coverage remains the two accepted
one-day imports (17,280 rows each). The requested 2026-07-09→2026-08-08 backfill
was optional; avoiding a large external write kept this safety iteration bounded
and prevented accidental tuning. The short stress used real Binance history only
and labeled the synthetic suffix explicitly.

## 28. Security scan

Repository search found no Phase-7.5 private API, credential handling, withdrawal,
leverage, margin, futures, private WebSocket, `create_order` or `place_order`
surface. Matches in documentation/config are reviewed declarations or forbidden
terms, not callable real-trading code.

## 29. Confirmation: NO real trading

Confirmed: no exchange credentials, private endpoints, real orders, withdrawal,
shorts, futures or leverage were added or invoked. No LLM, agent, evolution, news
or Telegram layer was added. No new 30-day Decision/Risk/Paper replay was run.

## 30. Readiness recommendation for Phase 8.0

Phase 7.5 meets its safety Definition of Done, but Phase 8.0 must not begin
automatically. Start only under a separate approved specification and preserve
the immutable laws and experiment protocol. Before unattended execution, resolve
hard-kill reconciliation; before using cross-venue state for enforcement, design
and independently validate a new version instead of tuning v1. Phase 8.0 is not
implemented here.

## Reproduction commands

```powershell
pytest
python -m compileall -q src tests migrations scripts
alembic current
alembic heads
python scripts/run_stress_lab.py --persist --output artifacts/phase7_5_stress_suite_persisted.json
python scripts/run_historical_stress.py --output artifacts/phase7_5_historical_stress.json
python scripts/verify_stress_audit.py
```
