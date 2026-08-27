# Monster operator CLI

Phase 9.0A.2 provides compact, read-only operational views over the existing
local API and PostgreSQL state. It does not start runtime components, agents,
replay or trading operations.

Phase 9.0A.3 adds `funnel` and `watchdog`. They aggregate existing immutable
audit rows and diagnose technical liveness without invoking financial services.

From the repository root:

```powershell
.\.venv\Scripts\python.exe -m monster.cli status
.\.venv\Scripts\python.exe -m monster.cli n
.\.venv\Scripts\python.exe -m monster.cli experiment
.\.venv\Scripts\python.exe -m monster.cli sources
.\.venv\Scripts\python.exe -m monster.cli market
.\.venv\Scripts\python.exe -m monster.cli warnings
.\.venv\Scripts\python.exe -m monster.cli funnel
.\.venv\Scripts\python.exe -m monster.cli watchdog
.\.venv\Scripts\python.exe -m monster.cli coverage
.\.venv\Scripts\python.exe -m monster.cli derivatives
.\.venv\Scripts\python.exe -m monster.cli derivatives BTC/USDT
.\.venv\Scripts\python.exe -m monster.cli derivatives-coverage
.\.venv\Scripts\python.exe -m monster.cli timeframes BTC/USDT
.\.venv\Scripts\python.exe -m monster.cli market-context
.\.venv\Scripts\python.exe -m monster.cli breadth
.\.venv\Scripts\python.exe -m monster.cli stablecoins
.\.venv\Scripts\python.exe -m monster.cli context-coverage
```

The PowerShell-friendly wrapper is equivalent:

```powershell
.\monster.cmd status
.\monster.cmd n
```

After installing the project into the active environment, the console entry
point is also `monster status`, `monster n`, and so on.

Use `--json` on any command for a compact technical projection. Human-readable
output is the default. `--url` selects another local API URL when needed.
For `funnel` and `watchdog`, `--window` accepts `current_session`, `last_1h`,
`last_6h`, or `last_24h`. Exact semantics are in `DECISION_FUNNEL.md`.
For `coverage`, it accepts `current`, `24h`, `7d`, or `all`; the default is
`all`. Exact temporal semantics are in `FORWARD_COVERAGE.md`.

`research-strategies` is a file-backed research view. It reads only the latest
immutable `artifacts/phase9_1_1/comparison.json`; it does not call live trading
services and never starts historical replay:

```powershell
.\monster.cmd research-strategies
.\monster.cmd research-strategies --json
```

If the artifact is absent, the command fails closed and explains that a
separate explicit bounded run is required.

Commands:

- `status`: runtime, database, Binance/Bybit, external intelligence, agent
  readiness, financial readiness, risk gate, uptime and warning count;
- `n`: the minimal Phase 8.6 sample-size view;
- `experiment`: expanded immutable Phase 8.6 identity and cohort counts;
- `sources`: per-source collector/cursor/document summary;
- `market`: candle/trade freshness, venue health and gaps;
- `warnings`: only active issues and whether each blocks financial readiness.
- `coverage`: calendar/LIVE/offline/recovery duration, UTC distribution,
  provenance, expected/observed Decision cycles and coverage-only quality.
- `research-strategies`: last saved exploratory strategy comparison only.
- `derivatives`: saved Phase 9.2 research/shadow snapshots, optionally one symbol.
- `derivatives-coverage`: per-venue/symbol/data-type bounded-pilot coverage and
  the exact denominator definition.
- `timeframes`: one symbol's immutable 1m/5m/15m/1h/4h/1d context.
- `market-context`: whole-market research/shadow summary and leadership.
- `breadth`: per-timeframe positive/valid/configured denominators.
- `stablecoins`: public USDT/USD, USDC/USD and USDT/USDC context.
- `context-coverage`: per-symbol/timeframe complete/partial/missing pilot coverage.

The HTTP client deliberately implements GET only. Phase 8.6 data is projected
from indexed repository queries; when a currently running older app process
does not yet expose `/forward/operator-status`, the CLI falls back to direct
read-only PostgreSQL queries. No state transition or audit mutation is made.
The same rolling-deployment fallback applies to `/operator/coverage`.
The Phase 9.2 commands likewise fall back to the immutable local
`artifacts/phase9_2/pilot.json` while the untouched older production process does
not yet expose the new GET routes. Viewing never starts a collector or replay.
Phase 9.3 commands use the same rolling-deployment pattern with immutable
`artifacts/phase9_3/pilot.json`; they never launch aggregation or public requests.

The source document count uses `GROUP BY source_id` over the existing indexed
column. No schema migration or large payload scan is required.

## Research universe

After migration `0021` and a normal operator-controlled deployment,
`monster.cmd universe` reads the point-in-time research catalogue. It supports
`--as-of`, repeated `--venue`, `--market-type`, `--quote`, `--knowledge-mode`,
and `--json`. `monster.cmd universe-audit --as-of ...` compares historical and
current membership. Both commands are GET-only and have no trading-config fallback.
