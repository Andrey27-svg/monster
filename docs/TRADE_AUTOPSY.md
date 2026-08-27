# Trade Autopsy

Trade Autopsy is a deterministic, downstream investigation of an already
completed Paper trade. It never opens, closes, sizes, blocks, or modifies a trade.
The causal rules are frozen in [CAUSAL_PROTOCOL.md](CAUSAL_PROTOCOL.md).

## Information boundary

The immutable `TradeThesisSnapshot` records what can be reconstructed immediately
before/at entry: Decision reasons, Feature/Scanner input, Risk status, expected
stop/targets/max hold, and known event IDs. Missing audit fields remain explicit.

```text
BEFORE ENTRY: closed OHLCV/features, Scanner/Decision/Risk, Regime/Shock, known events
AT ENTRY: actual Paper fill, original thesis and expected structure
DURING TRADE: market path, benchmark, transitions, venue/event timing
AT EXIT: immutable fills, gross PnL, fees, exit reason, MAE/MFE
AFTER EXIT: bounded diagnostic path only; never entry-quality evidence
```

Modes are not aliases:

- `LIVE_KNOWLEDGE` uses Phase-8 `MONSTER_KNOWN_AT_TIME`;
- `RETROSPECTIVE_RESEARCH` may show historically published but later discovered evidence;
- `MARKET_ONLY` forbids external events.

## Timeline and market study

Each result contains `PRE_ENTRY`, `ENTRY`, `EARLY_TRADE`, `MID_TRADE`,
`PRE_EXIT`, `EXIT`, and `POST_EXIT` windows. Early/mid/pre-exit boundaries scale
with holding duration; configured pre/post bounds and all raw UTC times remain.

Benchmark v1 is `0.30 BTC + 0.20 ETH + 0.50 equal-weight universe`, renormalized
when a component is unavailable. Asset, benchmark and abnormal returns are stored
separately. Move onset uses the first cumulative move beyond
`max(0.50%, 1.5 × pre-entry ATR14 / entry price)`.

MAE/MFE use only closed candles in the completed trade window. Post-exit return,
MAE and MFE are descriptive. Minute OHLCV cannot recover intraminute ordering.

## Hypotheses and quality

Multiple hypotheses coexist. Each has evidence for, evidence against, missing
evidence, temporal/market/source consistency, categorical strength and a
fingerprint. There is no causal percentage. `UNKNOWN` and
`MULTIFACTOR_UNRESOLVED` are normal outputs.

The autopsy identity includes one combined evidence fingerprint over the trade,
entry thesis, market dataset and gaps, intelligence snapshot/coverage,
Regime/Shock observations and cross-exchange snapshots. Any such change creates a
linked immutable revision. Aggregate experience counts only the latest revision
per logical trade, so historical corrections cannot inflate sample size.

Process quality uses only entry-time evidence and is independent from outcome.
False breakout and post-exit reversal are diagnostics; they do not retroactively
make an entry bad. Quality is reported separately for market, external, timing,
source and cross-exchange inputs.

## Persistence and interfaces

Migration 0018 stores compact gzip autopsy/experience payloads and audit events.
Tables are append-only; changed evidence produces a linked revision. The CLI is:

```powershell
python scripts/autopsy_trades.py --account-id <saved-account> --trade-id <position-id>
python scripts/autopsy_trades.py --account-id <saved-account> --limit 20 --mode MARKET_ONLY --resume
```

Read-only endpoints:

```text
GET /autopsy/trades/{trade_id}
GET /autopsy/history
GET /autopsy/experience
GET /autopsy/experience/summary
GET /autopsy/timeline/{trade_id}
GET /autopsy/hypotheses/{trade_id}
```

Filters include symbol, time, win/loss, process quality, attribution, Regime,
Shock, evidence strength and mode. No endpoint writes financial state.
