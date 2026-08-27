# Runtime recovery contract

Phase 7.6 introduces a durable local runtime lifecycle. A runtime session is one
process lifetime. `clean_shutdown=true` is written only after market/regime tasks,
HTTP/WebSocket clients and database work have stopped. A previous session without
that marker is hard-kill evidence; elapsed wall time or heartbeat is not financial
truth.

## State machine

```text
STARTING -> RECONCILING -> BACKFILLING -> CATCHING_UP -> LIVE
                |              |              |          |
                +--------------+--------------+----------+-> RECOVERY_REQUIRED
                               +-> RECOVERY_BLOCKED_RESOURCE
LIVE <-> DEGRADED
any active state -> STOPPING -> STOPPED (clean marker written last)
```

New `OPEN_LONG` and every risk-increasing operation are permitted only in `LIVE`
after `CONSISTENT`, `RECOVERED` or not-required reconciliation. Ambiguous/corrupt
state becomes `RECOVERY_REQUIRED`; the system does not guess. Diagnostics and
proven risk-reducing Paper closes remain available.

Public market observation is not a risk-increasing operation and is therefore
started even when financial reconciliation ends in `RECOVERY_REQUIRED`. This is
deliberately asymmetric: Binance/Bybit WebSocket tasks may reconnect and restore
market evidence, while Decision, forward enrollment and every new-risk path stay
stopped. A financial invariant failure is never cleared merely because market
transport recovers.

The market status APIs report the transport path explicitly: task creation and
start, connection/handshake attempt, subscription, first message, disconnect and
bounded reconnect. Zero attempts after the startup grace period is
`START_NOT_ATTEMPTED`; an attempted initial handshake is `CONNECTING_FAILED`; a
lost prior connection is `RECONNECTING`. These states are diagnostic only and do
not mutate durable recovery history.

## Authoritative financial evidence

| Fact | Source of truth | Verification |
|---|---|---|
| cash | `paper_accounts.cash_balance` | ordered `paper_transactions.balance_before/after` chain from starting balance |
| realized PnL | `paper_accounts.realized_pnl` | sum of immutable fill realized PnL |
| fees | `paper_accounts.total_fees` | sum of fill fees; no second fee during recovery |
| fills | `paper_transactions` | unique transaction and command identities |
| positions | `paper_positions` | reconstructed from OPEN/PARTIAL_CLOSE/CLOSE fills |
| reservations/approvals | `risk_decisions` | reservation state, approved notional and command binding |
| thesis/symbol/portfolio exposure | positions plus active Risk reservations | existing deterministic exposure builder |
| explanation | decision audit | explanatory evidence, never a balance override |

Paper account, position and fill changes already commit in one PostgreSQL
transaction. Therefore a crash cannot legitimately leave half a Paper fill. The
cross-transaction recovery rules are deliberately narrow:

- `RESERVED` and no matching Paper fill: release the reservation;
- `RESERVED` and exactly matching atomic Paper fill: finalize Risk from the fill;
- `EXECUTED` and matching fill: consistent;
- `EXECUTED` without fill, mismatched fill, or released/rejected approval with a
  fill: ambiguous/corrupt and fail closed.

Every recovery action has a deterministic key and append-only `PLANNED`/`APPLIED`
events. Risk finalize/release are idempotent. Running reconciliation twice cannot
release twice, duplicate cash, fees or fills.

## Offline market recovery

Coverage is planned per `venue × symbol × timeframe × source`, never from one
global timestamp. Closed Binance and Bybit 1m candles are recovered through
existing public REST adapters. Requests are sequential by default, bounded to
1,000 rows, retried with exponential backoff and jitter, and capped at two workers
(default one). Resume derives the first missing minute from PostgreSQL; heartbeat
is not trusted as a market cursor.

An existing closed candle is compared field-for-field. A conflicting historical
response is recorded and never silently overwrites the trusted row. Exact overlap
is idempotent. Full historical order books and arbitrary raw trades are
`NOT_RECOVERABLE`; Monster never synthesizes them.

`market_provenance_ranges` stores compact range evidence instead of copying OHLCV:

- `event_start/event_end`: when market events happened;
- `observed_at`: when Monster discovered them;
- `ingested_at`: when they entered the system;
- `LIVE_OBSERVED`, `BACKFILLED`, or `RECONSTRUCTED` ingestion mode.

Future news collectors can extend this contract with `published_at` and
`first_seen_at`. No news collection exists in Phase 7.6.

## Catch-up and the no-phantom-trading law

Catch-up is market-only: closed OHLCV → Features → optional historical
cross-exchange observation → Regime → Systemic Shock. It has no Decision, Risk or
Paper dependency. It does not generate trades, stops or fills for an offline
interval. An open Paper position is reconciled first and then marked using
current/reconstructed market state. A stop crossed while the PC was off is not
retrospectively fabricated; that question belongs to explicit Replay.

Before `LIVE`, required Binance candle coverage and existing analytical readiness
must pass. Bybit remains shadow-only and may degrade diagnostics without weakening
critical Binance readiness.

## Compatibility, status and limits

Every session records project version, Alembic revision and a SHA-256 fingerprint
of critical financial/market configuration. A mismatch fails closed. Startup
planning estimates requests/storage; insufficient disk produces
`RECOVERY_BLOCKED_RESOURCE`. GPU is disabled.

```text
GET /runtime/status
GET /runtime/recovery
python scripts/monster_runtime.py status
python scripts/monster_runtime.py recovery
python scripts/monster_runtime.py inspect
```

Local runtime is not 24/7 availability. While the PC is off it observes nothing,
cannot reconstruct arbitrary order books/raw trades, and performs no Paper
execution. Backfilled candles can be valid price history but are not equivalent
to information observed live for causal research.
