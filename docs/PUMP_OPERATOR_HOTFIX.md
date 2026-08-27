# Pump current-state and Operator CLI hotfix

This maintenance change is read-only with respect to financial state. It does
not alter baseline-v1, Risk, the sealed Phase 8.6 configuration, Pump thresholds,
or the 61-candle requirement. Pump remains `RESEARCH_SHADOW_ONLY` and
`opens_trades=false`.

## Pump root cause

The current endpoint and history endpoint both used PostgreSQL in production,
but selected different shapes of data:

- `/operator/pump` requested the latest 61 rows and then the detector retained
  only closed rows;
- `/operator/pump-history` prefetched a broad time range and point-in-time
  filtered it for each minute.

During live observation, the newest stored row for every configured symbol is
the current open candle. It occupied one of the 61 current slots. The detector
discarded it, leaving 60 closed candles, so every symbol became ineligible. A
real read-only audit reproduced exactly `61 rows = 60 closed + 1 open` for all 12
symbols. The database did contain sufficient durable history.

The fix adds `get_latest_closed_at`: it selects `is_closed=true`,
`close_time<=as_of`, and `updated_at<=as_of`, orders by open time, and limits
after those predicates. `load_current_pump_histories` uses this query for all
symbols. The update-time condition preserves knowledge-time semantics for live
and backfilled rows; future candles are never used. Missing/gapped histories
still produce honest `UNKNOWN_DATA`.

After the patch, the real PostgreSQL audit returned 61 eligible point-in-time
closed candles for every symbol and Pump `eligible_symbols=12/12`. A current
assessment and history assessment at exactly the same `as_of`, source, and
database state were equal.

## Operator CLI root causes and hardening

The original local networking incident was caused by environment proxy handling:
PowerShell reached loopback directly while `httpx` inherited proxy settings and
returned a gateway response. The current source already establishes the correct
base invariants: `http://127.0.0.1:8000` and `trust_env=False`.

The remaining status/market discrepancy had two CLI-level causes:

- `status` treated several requests as optional and the old client converted
  transport/JSON failures into `None`, so it could appear to work with missing
  diagnostics;
- `market` requires both `/market/status` and
  `/market/multi-exchange/status`, while the direct PowerShell check exercised
  only the first endpoint. Each concurrent request also created its own client,
  and the generic error omitted the URL, HTTP status/body, and JSON failure type.

`OperatorClient` now owns one centralized client factory. Both single and batch
GETs use `trust_env=False`; a batch shares one `AsyncClient`. Optional means only
an explicit 404/503, never a hidden connection or malformed-JSON failure. Errors
include method, complete local URL, exception or HTTP status, and bounded body
context. The CLI message is command-neutral rather than incorrectly saying that
every failure is a status failure.

## Ledger 45–50 read-only audit

All six records came from `FORWARD_VALIDATION_SERVICE` for trade
`b394de21-3d5b-4e8c-b509-78a0e316d893`:

| Sequence | Type | Meaning |
|---:|---|---|
| 45 | `CANDIDATE_CREATED` | candidate lifecycle |
| 46 | `ELIGIBILITY_CHECKED` | `ELIGIBLE` audit decision |
| 47 | `ENROLLED` | forward cohort enrollment |
| 48 | `ENTRY_ATTEMPTED` | execution lifecycle |
| 49 | `ENTRY_FILLED` | entry fill lifecycle |
| 50 | `POSITION_OPENED` | open-position lifecycle |

None is `TRADE_COMPLETED`; therefore none can increase authoritative N. No
ledger row was changed or deleted.

The database advanced after the N=11/sequence=50 observation in the supplied
prompt. Sequences 58 and 62 are two distinct genuine `TRADE_COMPLETED` events,
each backed by a result identity. Current state is consequently N=13, sequence
64, 13 result rows, result/ledger identity equality, and integrity
`CONSISTENT`. This was observed read-only and was not created by the hotfix.

## Verification evidence

The reproducible read-only artifact is
`artifacts/pump_operator_hotfix/audit.json`. It includes raw/latest closed
counts, Pump current/history output, ledger events after sequence 44, forward
integrity, financial reconciliation, and frozen experiment fingerprints.

