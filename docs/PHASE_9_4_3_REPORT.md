# Phase 9.4.3 — Market WebSocket Startup / Recovery Hotfix

## Verdict

`DONE — CODE_READY_RESTART_REQUIRED`. Production was not stopped, restarted,
killed, monkey-patched or replaced, and no second Uvicorn was started. No
migration or financial replay was run.

## Exact root cause

The failure was a startup-wiring/state-machine deadlock, not a transport failure.
FastAPI completed reconciliation before creating background tasks. When
reconciliation returned `CORRUPTED`, the runtime entered `RECOVERY_REQUIRED`.
One shared condition then skipped the entire background block, including both
the critical Binance `MarketObserver` and the Bybit shadow coordinator:

```text
reconciliation -> RECOVERY_REQUIRED
                  -> skip market task creation
                  -> Binance attempts = 0, Bybit attempts = 0
                  -> no live candles -> market readiness cannot recover
```

The same gate correctly protected Decision and financial workers, but was too
broad for unsigned public observation. Task references were not lost and the
event loop was not blocked: the tasks were never created. Consequently
`websocket_reconnects=0` was accurate but ambiguous; no reconnect loop existed to
increment it.

The financial reconciliation failure is separate and remains authoritative. Its
two affected position identities,
`00fd18ac-cab3-4847-b093-b323b1698b63` and
`a45a9b5b-dffc-409c-a0b6-052700751802`, are recorded in append-only runtime
transition evidence with quantity/status/notional invariant failures. This
hotfix does not edit, infer or reconcile financial state.

## Before-state evidence

Captured 2026-08-20 before code changes:

- production PID/port owner: `10664`, `127.0.0.1:8000`;
- session: `d2c97688-cb25-4e9b-a8f8-aab2c4172dc0`;
- runtime: `RECOVERY_REQUIRED`, clean restart, reconciliation `CORRUPTED`;
- PostgreSQL healthy; schema revision `20260818_0023` compatible with itself;
- Binance and Bybit `DISCONNECTED`, attempts/events/reconnects all zero;
- latest Binance closed candles: 2026-08-19 18:12:59.999 UTC;
- `/ready=false`, `new_risk_allowed=false`, Decision `STOPPED`;
- research collector `STOPPED`, stored snapshots preserved;
- Phase 8.6 `COLLECTING`, N=11, no open trades;
- baseline fingerprint
  `656b663e53a9dfa4041606648434aab1133168b0d83604cda0040cd229091445`;
- financial fingerprint
  `a414e48889bcedb869566a997ce6e7843756852959fdcc706345757c55b4d59d`.

## Transport and proxy evidence

Runtime endpoints are:

| Venue | Endpoint | Subscription | Heartbeat |
|---|---|---|---|
| Binance | `wss://data-stream.binance.vision:443/stream` | combined URL, 12 × (`trade`, `kline_1m`) | library ping 20s, timeout 60s |
| Bybit | `wss://stream.bybit.com:443/v5/public/spot` | 36 topics in groups of 10: trade, 1m kline, depth-50 | application ping every 20s |

`websockets==15.0.1` defaults to environment/system proxy discovery. `HTTP_PROXY`,
`HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY` were unset, `urllib.getproxies()` was empty
and WinHTTP reported direct access. Short probes using the same Python,
WebSocket library, endpoints and all 12 symbols succeeded both with default
behavior and explicit `proxy=None`:

- Binance default: first live `trade`, 11.365s;
- Binance bypass: first live `kline`, 6.801s;
- Bybit default: first data `kline.1.BTCUSDT`, 10.848s;
- Bybit bypass: first data `kline.1.BTCUSDT`, 10.947s.

Therefore `trust_env`/proxy was not causal and production WebSocket policy was
not changed. TCP port success alone was insufficient because it proves neither
TLS/WebSocket upgrade, subscription, task scheduling nor event consumption.

## Changes

- public Binance and Bybit observation tasks now start independently of
  `RECOVERY_REQUIRED`/`RECOVERY_BLOCKED_RESOURCE`;
- Decision, forward, research, regime and all financial/new-risk paths retain
  the previous fail-closed gate;
- top-level and multi-exchange child task references are retained and unexpected
  task exceptions are logged/surfaced;
- process-local diagnostics now record task created/started/running, connect
  attempts, successful connections, disconnects, handshake failures, reconnect
  attempts, subscription, first message and sanitized stage-specific last error;
- liveness explicitly reports `START_NOT_ATTEMPTED`, `TASK_NOT_RUNNING`,
  `CONNECTING`, `CONNECTING_FAILED`, `RECONNECTING`, `CONNECTED` or `STOPPED`;
- existing exponential reconnect is bounded at 30 seconds; Bybit jitter is also
  capped so it cannot exceed the configured maximum;
- `/market/status` exposes primary Binance transport/task diagnostics;
- `/market/multi-exchange/status` exposes Bybit diagnostics and child-task state;
- `scripts/probe_public_websockets.py` provides a bounded, read-only standalone
  default-vs-bypass transport probe.

No Decision, Scanner, Risk, Paper, Phase 8.6, baseline, private API, LLM or GPU
logic changed. Diagnostics are in memory and no schema/persistence change was
introduced.

## Recovery and activation

After a normal restart, public market tasks will run even if financial
reconciliation remains blocked. Successful market reconnect can restore current
candles/features and expose gap evidence, but it cannot override the present
financial `CORRUPTED` result. `/ready` and `new_risk_allowed` remain false until
both financial reconciliation and actual analytical readiness are valid.

The current PID still runs pre-hotfix Python code, so its after-state is expected
to match the before-state: disconnected market, stale candles,
`RECOVERY_REQUIRED`, Decision/research stopped, Phase 8.6 unchanged. Activation
requires an operator-controlled normal restart; this report does not prescribe
manual edits to financial state.

Operator activation order:

1. In the original Monster terminal, use `Ctrl+C` and wait for the normal clean
   shutdown to complete. Do not use `Stop-Process`.
2. Confirm that port 8000 no longer has a `LISTENING` owner with
   `netstat -ano | Select-String ':8000'`.
3. From the repository root start exactly one process with
   `.\.venv\Scripts\python.exe -m uvicorn monster.api.app:app --app-dir src`.
4. Inspect `.\monster.cmd status`, `.\monster.cmd market`,
   `Invoke-RestMethod http://127.0.0.1:8000/runtime/recovery` and
   `Invoke-RestMethod http://127.0.0.1:8000/ready`.

The expected transport outcome is non-zero attempts followed by live messages.
The expected financial outcome may still be `RECOVERY_REQUIRED` because the
preserved reconciliation corruption is outside this hotfix and must not be
auto-cleared.

## Verification

- Phase 9.4.3 tests: 46 collected/passed (39 lifecycle/provider cases, one
  API task-retention case and six scope/fingerprint guards);
- full suite: 966 passed, one pre-existing Starlette deprecation warning;
- `python -m compileall -q src tests scripts`: passed;
- isolated public probes: Binance PASS, Bybit PASS in both proxy modes;
- Alembic current/head: `20260818_0023`; no migration created/applied;
- production PID before/after: `10664` / `10664`.

## Legal-by-Design

`docs/LEGAL_RU.md` and `docs/PRODUCT_LEGAL_BOUNDARIES.md` were reviewed. The
change is internal public-market-data reliability only: no execution, custody,
private API, user recommendation, subscription or product boundary changed.
`LEGAL_REVIEW_REQUIRED=NO`; **LEGAL DOCS REVIEWED — NO CHANGES REQUIRED**. This
is not a statement of full legal compliance.
