# Phase 9.0A.4 — Live Decision Runtime Wiring

## Scope

This iteration wires the existing production components:

```text
Binance public WebSocket closed 1m candle
  -> CandleService validation/persistence
  -> FeatureService.snapshot_at(close_time)
  -> ScannerService (configured 12-symbol universe)
  -> baseline-v1 DecisionExecutionService
  -> RiskControlledPaperService
  -> PaperExchange
  -> existing Phase 8.6 observational enrollment poller
```

It creates no strategy, financial configuration, enrollment rule, table or
migration. There are no real exchange orders or private APIs.

## Trigger and cadence

`MarketObserver.subscribe_closed_candles()` publishes a candle only after a
closed WebSocket kline has passed validation and persistence. The coordinator is
therefore event-driven at the 1m boundary. A short 150 ms debounce coalesces
near-simultaneous symbols; a one-second wait exists only for bounded retry of an
already observed event. There is no tick loop, intraminute Decision evaluation or
GPU/LLM work.

The durable evaluation identity is:

```text
(account_id, symbol, candle.close_time, decision_version)
```

The SQL lookup uses the existing compact-history index. `DecisionResult` IDs,
Risk intent/reservation IDs, Paper command IDs and Forward enrollment identities
retain their existing deterministic/idempotent contracts.

## Fail-closed financial readiness

Before input preparation and again immediately before execution, all of these
must hold:

- runtime state is `LIVE`;
- `new_risk_allowed=true`;
- required PostgreSQL is available;
- Binance provider is connected;
- no unresolved critical candle gap exists;
- all configured symbols have READY, fresh, closed-only features at or before T;
- the evaluated symbol's FeatureSnapshot ends exactly at the live event boundary.

`NO_ACTION`, `WATCH` and `HOLD` remain non-executable. `OPEN_LONG` still goes only
through Risk; REJECTED creates no Paper position, while APPROVED/REDUCED uses the
exact authorized notional. Forward collection still observes only an actual new
durable Paper OPEN fill.

## Recovery and provenance invariant

Startup/gap REST backfill invokes `CandleService` directly and never publishes to
the observer's live closed-candle channel. Forming candles are also excluded.
Events received before the runtime is already `LIVE` are discarded rather than
queued for later financial evaluation. Thus catch-up restores analytical state
but cannot create a retroactive Paper trade. The first accepted WebSocket close
observed after `LIVE` may evaluate normally.

`snapshot_at(T)` is uncached and applies the existing calculator cutoff, so a
candle after T is unavailable and cannot alter the Decision input. Live logs mark
the source provenance as `LIVE_OBSERVED`.

## Failure and shutdown behavior

A symbol-level exception is logged with symbol and decision timestamp; other
symbols continue. A stopped coordinator remains visible to watchdog as
`DECISION_RUNTIME_STOPPED`. Clean shutdown first stops admission of new Decision
cycles and awaits the current cycle, then stops Forward and market services and
writes the existing clean runtime marker.

Read-only status:

```text
GET /operator/decision-runtime
GET /operator/funnel
GET /operator/watchdog
```

The status reports event/evaluation counts, duplicates prevented, per-symbol
counts, pending events, errors, evaluations/minute and cycle latency.
