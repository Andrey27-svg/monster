# Monster — Market Analytics, Evidence Research и Paper Simulation

The Pump current-state hotfix loads its 61-candle warmup from durable closed
point-in-time rows, so a restart does not require 61 new RAM-only minutes. The
Operator CLI uses one proxy-isolated local HTTP client with actionable errors.
See [`docs/PUMP_OPERATOR_HOTFIX.md`](docs/PUMP_OPERATOR_HOTFIX.md).

Phase 9.5.1B adds an explicit Decimal quantity policy and offline, audited
financial-reconciliation repair. It uses proven storage-rounding bounds plus
instrument metadata—never a global epsilon—and cannot alter money or forward
ledger evidence. See
[`docs/DECIMAL_FINANCIAL_POLICY.md`](docs/DECIMAL_FINANCIAL_POLICY.md),
[`docs/FINANCIAL_RECONCILIATION.md`](docs/FINANCIAL_RECONCILIATION.md), and
[`docs/PHASE_9_5_1B_REPORT.md`](docs/PHASE_9_5_1B_REPORT.md).

Phase 9.4.1 adds a financially isolated continuous research-evidence branch.
Phase 9.5 adds a separate on-chain/event/fundamental research foundation. It is
read-only, point-in-time, append-only, and has no live trading connection.
After the next normal application restart it reuses existing closed 1m events,
samples public derivatives/stablecoin context at bounded cadence, and stores
versioned point-in-time snapshots append-only in PostgreSQL. It never affects
`/ready`, Decision, Risk, Paper, baseline-v1, or Phase 8.6. Read-only commands:
`monster.cmd research-evidence`, `research-coverage`, and `research-overlap`.
See [docs/CONTINUOUS_RESEARCH_EVIDENCE.md](docs/CONTINUOUS_RESEARCH_EVIDENCE.md).

> Runtime schema upgrades are fail-closed. Approved cross-revision transitions
> are explicit downstream-only manifests and still require matching financial
> and active-forward fingerprints. See
> [`docs/RUNTIME_SCHEMA_COMPATIBILITY.md`](docs/RUNTIME_SCHEMA_COMPATIBILITY.md).
>
> Phase 9.0A adds an explicit bounded multi-agent research sandbox. Agents inspect
> only prepared evidence and cannot trade, query SQL/web/files, mutate Risk,
> Decision or Paper, or run automatically. See
> [`docs/AGENT_SANDBOX.md`](docs/AGENT_SANDBOX.md) and
> [`docs/AGENT_EVIDENCE_CONTRACT.md`](docs/AGENT_EVIDENCE_CONTRACT.md). Phase
> 9.0A.1 adds the fail-closed
> [`temporal-integrity-v1`](docs/TEMPORAL_INTEGRITY.md) boundary.
>
> Phase 9.0A.2 adds compact read-only owner commands. See
> [`docs/OPERATOR_CLI.md`](docs/OPERATOR_CLI.md).
>
> Phase 9.0A.3 adds a GET-only Decision funnel and experiment watchdog over
> existing immutable audit evidence. Phase 9.0A.4 now wires the already frozen
> `baseline-v1` path to accepted live closed 1m candles; the strategy, Risk,
> execution and Phase 8.6 rules remain unchanged. See
> [`docs/LIVE_DECISION_RUNTIME.md`](docs/LIVE_DECISION_RUNTIME.md).
>
> Phase 9.0A.5 adds honest calendar/LIVE/decision/provenance coverage over
> existing durable telemetry. Backfill never becomes live observation. See
> [`docs/FORWARD_COVERAGE.md`](docs/FORWARD_COVERAGE.md).
>
> Phase 9.1.1 adds an isolated Alternative Strategy Research Pack with six
> preregistered deterministic hypotheses, shared costs/risk/exits and immutable
> comparison artifacts. It is exploratory only and cannot affect live trading
> or Phase 8.6. See
> [`docs/ALTERNATIVE_STRATEGY_RESEARCH.md`](docs/ALTERNATIVE_STRATEGY_RESEARCH.md).

> Phase 8.6 adds preregistered, append-only forward evidence collection for new
> live Paper trades. It does not tune or execute the strategy. See
> [`docs/FORWARD_VALIDATION.md`](docs/FORWARD_VALIDATION.md) and
> [`docs/FORWARD_EVALUATION_PROTOCOL.md`](docs/FORWARD_EVALUATION_PROTOCOL.md).
>
> Phase 8.5 adds deterministic post-trade investigation with competing causal
> hypotheses and immutable experience memory. It does not learn or change the
> strategy. See [`docs/TRADE_AUTOPSY.md`](docs/TRADE_AUTOPSY.md) and
> [`docs/CAUSAL_PROTOCOL.md`](docs/CAUSAL_PROTOCOL.md).
>
> Phase 8.0 adds a deterministic public-information sidecar with immutable
> provenance, bounded RSS/Atom collection and no-look-ahead timelines. It is
> independent of market readiness and trading logic. See
> [`docs/SOURCE_INTELLIGENCE.md`](docs/SOURCE_INTELLIGENCE.md) and
> [`docs/EXTERNAL_DATA_PROVENANCE.md`](docs/EXTERNAL_DATA_PROVENANCE.md).
>
> Phase 7.6 provides durable local restart semantics: authoritative financial
> reconciliation, bounded Binance/Bybit candle recovery, provenance, fail-closed
> risk gating and verified PostgreSQL backup. See
> [`docs/RUNTIME_RECOVERY.md`](docs/RUNTIME_RECOVERY.md) and
> [`docs/LOCAL_BACKUP.md`](docs/LOCAL_BACKUP.md).

## Local start, safe stop and recovery status

```powershell
docker compose -p monster up -d postgres
\.venv\Scripts\alembic.exe upgrade head
\.venv\Scripts\python.exe -m uvicorn monster.api.app:app --app-dir src
```

Compact operator status from the repository root:

```powershell
.\monster.cmd status
.\monster.cmd n
.\monster.cmd experiment
.\monster.cmd sources
.\monster.cmd market
.\monster.cmd warnings
```

All commands are read-only; add `--json` for machine-readable output.

Stop with `Ctrl+C`; the clean marker is written only after background tasks stop.
After a PC/process crash, the next start detects the unfinished durable session,
reconciles Paper/Risk, restores public closed candles and blocks new risk until
`LIVE`. Check without SQL:

```powershell
\.venv\Scripts\python.exe scripts\monster_runtime.py status
\.venv\Scripts\python.exe scripts\monster_runtime.py recovery
```

Create, verify and restore-test a bounded backup:

```powershell
\.venv\Scripts\python.exe scripts\local_backup.py create --retention 3
\.venv\Scripts\python.exe scripts\local_backup.py verify backups\monster_....dump
\.venv\Scripts\python.exe scripts\local_backup.py restore-smoke backups\monster_....dump
```

Phase 1–6.75 функционально реализованы. Основной аналитический и paper-only контур по-прежнему использует Binance Spot; Phase 6.75 добавляет независимый публичный Bybit Spot источник и детерминированную cross-exchange аналитику только в shadow/read-only режиме.

Opportunity Score — это **не прогноз и не рекомендация buy/sell**. Direction отдельно подтверждает deterministic Decision Engine, а окончательный размер всегда задаёт Risk Engine. Paper Exchange выполняет только локальную симуляцию. Внешняя информация Phase 8.0 существует только как read-only evidence. Shorts, leverage, real orders, LLM, agents и Telegram отсутствуют.

Подробные границы компонентов описаны в [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Реализовано

- Binance Spot combined WebSocket: `<symbol>@trade` и `<symbol>@kline_1m`.
- Public REST `/api/v3/klines` для bounded startup backfill и gap recovery.
- Нормализованные `MarketUpdate`, `Candle` и `FeatureSnapshot`.
- PostgreSQL, SQLAlchemy repository, Alembic и idempotent candle upsert.
- Валидация OHLCV, freshness, последовательности и закрытия свечей.
- Детерминированные returns, SMA/EMA, RSI, Bollinger, volatility, ATR, momentum, volume и market-structure features без look-ahead.
- Отдельный Scanner, зависящий только от `FeatureSnapshot`; score decomposition, reasons и стабильный ranking.
- Детерминированный Paper Exchange: virtual RUB account, open/partial/full close, costs, PnL, mark-to-market, audit trail, idempotency и PostgreSQL persistence.
- Нормализованный REST depth snapshot, bid/ask walking, VWAP, partial/rejected fills и old-vs-realistic comparison без хранения full book.
- Отдельный replay pipeline: `SimulationClock`, bounded historical dataset, shared Features/Scanner, отдельный virtual account и approximate historical execution.
- Explicit paginated Binance history import и step/fast replay CLI; replay никогда не обращается к live cache или live order book.
- Детерминированный Risk Engine: stop-based sizing, portfolio/thesis/symbol/cluster caps, daily loss и drawdown guards, persistent audit и atomic capacity reservations.
- Baseline Decision Engine: WATCH/OPEN_LONG/HOLD/PARTIAL_CLOSE/CLOSE/NO_ACTION, ATR/structure stop, persistent thesis/audit и automatic historical replay.
- Machine-readable health/readiness/status и диагностические trade-ID counters.
- Explicit Binance/Bybit WebSocket lifecycle diagnostics and bounded reconnect;
  public observation starts in financial recovery while Decision/Risk remain
  fail-closed.
- Unit, API и repository tests без внешней сети; отдельные live smoke/soak проверки.
- Phase 6.6 Experiment Lab hardening: streaming metrics/gates, persistent active
  progress, mid-run checkpoint/resume, bounded shared replay snapshot cache,
  atomic candle upsert and soft/hard resource guards.
- Phase 6.7 bounded historical market: `MATERIALIZED` reference mode and default
  `STREAMING_SQL` mode, immutable dataset manifests, deterministic SQL chunks,
  rolling warmup windows, source-cursor checkpoints and mutation detection.
- Phase 8.0 external intelligence: versioned `SourceRegistry`, bounded RSS/Atom
  collectors, cursor/backfill semantics, immutable documents, provenance graph,
  claims/events, category reliability and read-only no-look-ahead timeline.
- Phase 8.5 Trade Autopsy: duration-aware trade timeline, deterministic market
  benchmark/event study, MAE/MFE, evidence FOR/AGAINST, competing hypotheses,
  process/outcome separation and append-only multi-label experience records.
- Phase 8.6 forward validation: sealed experiment/cohort fingerprints, exact
  entry-known snapshots, automatic exactly-once Paper enrollment, closed-result
  reconciliation, LIVE autopsy linkage, milestones and interim evidence export.
- Phase 9.0A research sandbox: stable evidence IDs, independent Bull/Bear/News/
  Source opinions, Skeptic critique, Coordinator conclusion, grounding metrics,
  provider abstraction, budgets and append-only audit. No live subscription or
  financial authority.
- Phase 9.1.1 research-only strategies: Trend, Breakout, long Mean Reversion,
  Volatility Expansion, Relative Strength and 1m-based Multi-Horizon Momentum;
  shared streaming replay, Risk/execution/exit semantics, symbol/time
  robustness, overlap and cash/Buy & Hold/frozen baseline controls.

## Alternative strategy research

The Operator command reads the last saved comparison and never starts replay:

```powershell
.\monster.cmd research-strategies
.\monster.cmd research-strategies --json
```

An explicit bounded run is documented separately. These results are a
development-sample comparison, not evidence of production edge.

## Phase 9.0A bounded research

Grounding (привязка вывода к конкретным доказательствам) требует evidence ID для
каждой factual claim. No evidence означает `UNKNOWN/UNSUPPORTED`. Prompt injection
(вредоносная инструкция во внешнем тексте) остаётся untrusted data. `ABSTAIN`
(отказ делать вывод при недостатке данных) считается нормальным результатом.

```powershell
.venv\Scripts\python.exe scripts\agent_sandbox.py analyze-synthetic --scenario conflict --provider deterministic
.venv\Scripts\python.exe scripts\agent_sandbox.py analyze-autopsy --limit 10 --provider disabled
.venv\Scripts\python.exe scripts\agent_sandbox.py inspect --run-id <run-id>
.venv\Scripts\python.exe scripts\agent_sandbox.py usage
```

Runtime provider defaults to `disabled`: there are no external calls, API keys
or costs. The deterministic provider is only an explicit test/diagnostic
implementation behind the generic provider protocol. A network model provider
is not implemented in this phase. Idle runtime makes zero agent calls. API is read-only:
`/agents/status`, `/agents/runs`, `/agents/runs/{id}/opinions`,
`/agents/runs/{id}/conclusion`, `/agents/usage`.

## Trade Autopsy

Autopsy operates only on completed saved Paper trades. It supports
`LIVE_KNOWLEDGE`, `RETROSPECTIVE_RESEARCH` and `MARKET_ONLY`; it never silently
mixes them. Run a bounded local range without replaying trading:

```powershell
.venv\Scripts\python.exe scripts\autopsy_trades.py --account-id <saved-account> --limit 20 --mode MARKET_ONLY --resume
```

Read-only results are available under `/autopsy/*`. `UNKNOWN` is a valid result;
correlation, timing and source reliability are not presented as causal proof.

## Forward validation

Create, seal and start a real evidence cohort before observing trades:

```powershell
.venv\Scripts\python.exe scripts\forward_validation.py create --name <name> --account-id default
.venv\Scripts\python.exe scripts\forward_validation.py seal --experiment-id <id>
.venv\Scripts\python.exe scripts\forward_validation.py start --experiment-id <id>
.venv\Scripts\python.exe -m uvicorn monster.api.app:app --app-dir src
```

Inspect without manual SQL:

```powershell
.venv\Scripts\python.exe scripts\forward_validation.py inspect --experiment-id <id>
.venv\Scripts\python.exe scripts\forward_validation.py report --experiment-id <id>
.venv\Scripts\python.exe scripts\forward_validation.py milestones --experiment-id <id>
```

The collector observes durable Paper outcomes only. It does not place/close
orders, cannot enroll replay/test trades, and never drops a losing or
autopsy-failed trade from the default report.

## External intelligence

The local application starts the external sidecar only with the real PostgreSQL
runtime and built-in market provider. Its API is read-only:

```text
GET /intelligence/sources
GET /intelligence/documents
GET /intelligence/claims
GET /intelligence/events
GET /intelligence/status
GET /intelligence/timeline
```

External feed failures are reported separately and do not make the market pipeline
unready. Full contracts and limitations are documented in
[`docs/PHASE_8_0_REPORT.md`](docs/PHASE_8_0_REPORT.md) and
[`docs/EVENT_TAXONOMY.md`](docs/EVENT_TAXONOMY.md).

Feature snapshots и scanner results вычисляются по запросу и кэшируются только в памяти. Новых persistent feature/scanner tables нет: source of truth остаются закрытые OHLCV candles.

## Конфигурация

Основные параметры находятся в [`.env.example`](.env.example).

| Переменная | Назначение |
|---|---|
| `MONSTER_DATABASE_URL` | PostgreSQL async URL |
| `MONSTER_DATABASE_REQUIRED` | При `true` readiness требует доступную БД |
| `MONSTER_MARKET_DATA_WS_URL` | Public Binance WebSocket |
| `MONSTER_MARKET_DATA_REST_URL` | Public Binance REST |
| `MONSTER_MARKET_DATA_MAX_AGE_SECONDS` | Максимальный возраст live trade event |
| `MONSTER_MARKET_DATA_BACKFILL_LIMIT` | Startup lookback, 1–1000 candles на symbol |
| `MONSTER_FEATURES_HISTORY_LIMIT` | Bounded history, default 500 |
| `MONSTER_FEATURES_MAX_AGE_SECONDS` | Freshness закрытой свечи, default 120 секунд |
| `MONSTER_MARKET_SYMBOLS` | Уникальные USDT-пары, от 10 до 20 |
| `MONSTER_SCANNER_QUIET_MAX_SCORE` | Верхняя граница `quiet`, default 30 |
| `MONSTER_SCANNER_NORMAL_MAX_SCORE` | Верхняя граница `normal`, default 55 |
| `MONSTER_SCANNER_INTERESTING_MAX_SCORE` | Верхняя граница `interesting`, default 75 |
| `MONSTER_PAPER_STARTING_BALANCE_RUB` | Начальный balance, default 1000 RUB |
| `MONSTER_PAPER_RUB_PER_USDT` | Fixed simulation rate, default 80 RUB/USDT |
| `MONSTER_PAPER_FEE_BPS` | Комиссия на сторону, default 10 bps |
| `MONSTER_PAPER_SPREAD_BPS` | Spread adjustment на сторону, default 5 bps |
| `MONSTER_PAPER_SLIPPAGE_BPS` | Slippage на сторону, default 5 bps |
| `MONSTER_PAPER_MAX_PRICE_AGE_SECONDS` | Максимальный возраст execution quote, default 120 секунд |
| `MONSTER_PAPER_ORDER_BOOK_DEPTH_LIMIT` | On-demand Binance depth levels, default/max 100 |
| `MONSTER_PAPER_ORDER_BOOK_MAX_AGE_SECONDS` | Строгий freshness snapshot, default 2 секунды |
| `MONSTER_PAPER_EXECUTION_FALLBACK_ENABLED` | Явно разрешить legacy candle fallback, default `false` |
| `MONSTER_PAPER_ADVERSE_BUFFER_BPS` | Отдельный adverse buffer, default 0 bps |
| `MONSTER_REPLAY_WARMUP_CANDLES` | Warmup до evaluation start, default 500 |
| `MONSTER_REPLAY_HISTORICAL_SPREAD_BPS` | Historical approximate spread на сторону, default 5 bps |
| `MONSTER_REPLAY_HISTORICAL_SLIPPAGE_BPS` | Historical approximate slippage на сторону, default 5 bps |
| `MONSTER_REPLAY_HISTORICAL_FEE_BPS` | Historical fee на сторону, default 10 bps |
| `MONSTER_RISK_MAX_RISK_PER_THESIS_PCT` | Максимальный риск одной thesis, default 0.5% equity |
| `MONSTER_RISK_MAX_NOTIONAL_PER_POSITION_PCT` | Notional одной позиции, default 10% equity |
| `MONSTER_RISK_MAX_SYMBOL_EXPOSURE_PCT` | Совокупный symbol exposure, default 15% equity |
| `MONSTER_RISK_MAX_TOTAL_EXPOSURE_PCT` | Total gross exposure, default 40% equity |
| `MONSTER_RISK_MAX_CORRELATED_CLUSTER_EXPOSURE_PCT` | Static cluster exposure, default 30% equity |
| `MONSTER_RISK_MAX_DAILY_LOSS_PCT` | Daily-loss HALT, default 2% day-start equity |
| `MONSTER_RISK_REDUCED_DRAWDOWN_PCT` | Порог REDUCED, default 5% от HWM |
| `MONSTER_RISK_MAX_DRAWDOWN_PCT` | Порог HALTED, default 10% от HWM |
| `MONSTER_RISK_MAX_OPEN_POSITIONS` | Positions + unresolved reservations, default 5 |
| `MONSTER_RISK_MINIMUM_CASH_RESERVE_PCT` | Неснижаемый cash reserve, default 20% equity |
| `MONSTER_RISK_ESTIMATED_EXECUTION_COST_BPS` | Cost buffer в sizing, default 30 bps |
| `MONSTER_DECISION_VERSION` | Version immutable baseline policy, default `baseline-v1` |
| `MONSTER_DECISION_MINIMUM_CONFIRMATIONS` | Требуемые independent confirmations из 6, default 5 |
| `MONSTER_DECISION_STOP_ATR_MULTIPLE` | ATR component market stop, default 2 |
| `MONSTER_DECISION_SUPPORT_BUFFER_ATR` | Buffer ниже 20-candle low, default 0.25 ATR |
| `MONSTER_DECISION_TAKE_PROFIT_REWARD_RISK` | Full deterministic target, default 2R |
| `MONSTER_DECISION_PARTIAL_CLOSE_REWARD_RISK` | Partial target, default 1R |
| `MONSTER_DECISION_MAX_HOLDING_MINUTES` | Maximum thesis age, default 60 минут |
| `MONSTER_DECISION_REQUESTED_OPEN_NOTIONAL_RUB` | Request ceiling перед Risk Engine, default 100 RUB |
| `MONSTER_EXPERIMENT_RSS_SOFT_LIMIT_MB` | RSS warning/throttle boundary, default 1536 MiB |
| `MONSTER_EXPERIMENT_MAX_RSS_MB` | Hard RSS checkpoint/pause boundary, default 2048 MiB |
| `MONSTER_EXPERIMENT_CPU_SOFT_LIMIT_PERCENT` | Average CPU warning/throttle boundary, default 60% |
| `MONSTER_EXPERIMENT_CACHE_MAX_ENTRIES` | Bounded replay Feature/Scanner LRU, default 4096 |
| `MONSTER_EXPERIMENT_CHECKPOINT_INTERVAL_STEPS` | Mid-run checkpoint cadence, default 300 steps |
| `MONSTER_EXPERIMENT_PROGRESS_INTERVAL_STEPS` | Compact progress cadence, default 60 steps |
| `MONSTER_FORWARD_VALIDATION_ENABLED` | Enable observational forward reconciliation, default `true` |
| `MONSTER_FORWARD_POLL_INTERVAL_SECONDS` | Bounded durable-state poll cadence, default 5 seconds |
| `MONSTER_FORWARD_MAX_WORKERS` | Forward workers, default 1, hard maximum 2 |
| `MONSTER_FORWARD_SCAN_LIMIT` | Maximum saved fills inspected per pass, default 1000 |
| `MONSTER_FORWARD_ACCOUNT_ID` | Sealed Paper account identity, default `default` |
| `MONSTER_FORWARD_GPU_ENABLED` | Must remain `false` in Phase 8.6 |

Default universe: `BTC`, `ETH`, `SOL`, `BNB`, `XRP`, `DOGE`, `ADA`, `AVAX`, `LINK`, `DOT`, `LTC`, `BCH` к USDT. Она намеренно задаётся конфигурацией; ликвидность состава нужно периодически пересматривать.

`MONSTER_DATABASE_REQUIRED=false` включает временный in-memory repository только для разработки/smoke. Он не заменяет production PostgreSQL.

## Локальный запуск

Нужны Python 3.12+, Docker Compose и доступ к публичным Binance endpoints.

```powershell
Copy-Item .env.example .env
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
docker compose up -d postgres
alembic upgrade head
uvicorn monster.api.app:app --reload
```

Historical import выполняется только явной командой. Диапазон одной команды ограничен 92 днями; resume complete-page detection включён по умолчанию:

```powershell
python scripts/backfill_history.py --symbols BTC/USDT ETH/USDT SOL/USDT --start 2026-06-01 --end 2026-06-04
python scripts/replay_market.py --symbols BTC/USDT ETH/USDT SOL/USDT --start 2026-06-01 --end 2026-06-02 --mode fast --seed 7
python scripts/replay_market.py --symbols BTC/USDT ETH/USDT SOL/USDT --start 2026-06-01 --end 2026-06-02 --automatic-baseline --seed 7
python scripts/inspect_replay.py --session-id <replay-session-uuid>
```

Для end-to-end диагностики доступен выключенный по умолчанию флаг `--test-demo-manual-actions`. Он выполняет фиксированные TEST/DEMO open/partial-close/close в заданные моменты и никогда не преобразует Scanner score в trade.

Backfill использует public `GET /api/v3/klines`, страницы до 1000 candles, небольшую паузу между полными страницами и idempotent OHLCV upsert с source `binance_rest_history`. Каждая страница сразу записывается в PostgreSQL; `--resume` пропускает только полностью непрерывные уже записанные страницы и печатает progress в JSON. Для feature warmup нужно импортировать также период до replay `start_time`; default — 500 минут.

Примеры запросов:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod http://127.0.0.1:8000/ready
Invoke-RestMethod http://127.0.0.1:8000/market/status
Invoke-RestMethod 'http://127.0.0.1:8000/market/features/BTC%2FUSDT'
Invoke-RestMethod 'http://127.0.0.1:8000/scanner?limit=5&min_score=0'
Invoke-RestMethod 'http://127.0.0.1:8000/scanner/BTC%2FUSDT'
```

### Phase 6.75: public Bybit Spot shadow intelligence

The second venue is observational only. It never changes `FeatureSnapshot`, Scanner,
`baseline-v1`, Risk Engine, Paper Exchange prices/fills, or real-time readiness. No
API keys, private endpoints, derivatives, leverage, shorts, or order placement are
implemented.

```powershell
# Explicit bounded Bybit Spot historical import (source=bybit_rest_history)
python scripts/backfill_bybit_history.py --symbols BTC/USDT ETH/USDT SOL/USDT --start 2026-08-01 --end 2026-08-02

Invoke-RestMethod http://127.0.0.1:8000/market/venues
Invoke-RestMethod 'http://127.0.0.1:8000/market/venues/BTC%2FUSDT'
Invoke-RestMethod http://127.0.0.1:8000/market/cross-exchange
Invoke-RestMethod 'http://127.0.0.1:8000/market/cross-exchange/BTC%2FUSDT'
Invoke-RestMethod http://127.0.0.1:8000/market/multi-exchange/status
```

Canonical exchange identities are explicit: `venue`, canonical `BASE/QUOTE`, native
symbol, source timestamps and venue-native trade/update IDs. Prices and quantities
remain `Decimal`. Cross-exchange divergence uses the symmetric formula
`2*abs(a-b)/(abs(a)+abs(b))*10000`. The reference price is Binance when available,
otherwise an explicit Bybit fallback; prices are never silently averaged.

Historical candles share the existing venue-safe identity
`(symbol,timeframe,open_time,source)`: Binance history is
`binance_rest_history`, Bybit history is `bybit_rest_history`. Dataset manifests
report readiness and fingerprints independently for every venue/symbol. Live
Features explicitly read source `binance`, preventing Bybit data from contaminating
the accepted baseline.

API:

- `GET /health` — HTTP liveness.
- `GET /ready` — готовность analytical pipeline и отдельные blocking `reasons`, non-blocking `warnings` и component `checks`.
- `GET /market/latest`, `GET /market/status` — live trades и качество ingestion.
- `GET /market/candles/{symbol}?timeframe=1m&limit=100` — OHLCV.
- `GET /market/features` и `GET /market/features/{symbol}` — snapshots.
- `GET /scanner?limit=20&min_score=0` — ranking; `limit` 1–20, score 0–100.
- `GET /scanner/{symbol}` — score, rank, decomposition и reasons одной пары.
- `GET /paper/account` — cash, equity, PnL, fees и counters.
- `GET /paper/positions`, `GET /paper/positions/{position_id}` — marked positions.
- `POST /paper/orders/open` — `OPEN_LONG` по `notional_rub`.
- `POST /paper/orders/close` — full/partial close по fraction `(0,1]`.
- `GET /risk/status` — policy state, HWM/drawdown, PnL и portfolio exposures.
- `POST /risk/evaluate` — non-mutating hypothetical `RiskDecision`.
- `POST /paper/orders/risk-controlled/open` — production-like reserve → approved paper execution.
- `POST /paper/execution/compare` — non-mutating old-vs-realistic diagnostic.
- `WS /ws/market` — нормализованные live trade updates.

`min_score` фильтрует доступные результаты. Не готовые symbols возвращаются со state `unavailable`, без score/rank и с причиной.

## Feature definitions

Все признаки используют только закрытые `1m` candles с `close_time <= snapshot timestamp`.

| Feature | Определение | Минимум candles |
|---|---|---:|
| Return 1/5/15/60m | `close[t] / close[t-n] - 1` | 2/6/16/61 |
| SMA20/50 | Среднее последних 20/50 closes | 20/50 |
| EMA20/50 | `alpha=2/(period+1)`, seed=SMA | 20/50 |
| RSI14 | Wilder smoothing gains/losses | 15 |
| Bollinger 20×2 | SMA20 ± 2 population standard deviations | 20 |
| Bandwidth/position | `(upper-lower)/middle`, `(close-lower)/(upper-lower)` | 20 |
| Realized volatility 15/60m | Population std 1m log returns, не annualized | 16/61 |
| ATR14 | Среднее 14 true ranges | 15 |
| Momentum 5/15/60m | `close[t] - close[t-n]` | 6/16/61 |
| Volume | mean20, current/mean, population z-score; также quote volume | 20 |
| Market structure | Distances к SMA/EMA и 20-candle high/low | 50 |

Полный snapshot требует 61 непрерывную закрытую свечу. Меньшая история возвращает `insufficient_data`; malformed sequence — `invalid_data`. Decimal OHLCV преобразуется в double-precision `float` только внутри математического слоя.

No-look-ahead обеспечивается фильтром `close_time <= as_of`, исключением forming candles и проверкой строгой минутной последовательности. Изменение будущей свечи не влияет на исторический snapshot — это покрыто regression test.

## Opportunity Score

Score измеряет только интенсивность/необычность текущего состояния. Положительное и отрицательное движение получают одинаковую базовую интенсивность; знак сохраняется лишь в reason code.

| Component | Max | Основные входы и saturation scale |
|---|---:|---|
| Momentum | 20 | abs 5/15/60m momentum к close; 0.5%/1.2%/2.5% |
| Volume | 20 | excess volume ratio, abs z-score, quote-volume composite |
| Volatility | 15 | RV15/RV60 до 0.2%, ATR/close до 0.5% |
| Trend/structure | 20 | abs EMA/SMA distances и близость к 20-candle high/low |
| Bollinger | 15 | distance позиции от middle и bandwidth до 8% |
| RSI | 10 | отклонение за пределы нейтрального диапазона 40–60 |

Каждая компонента saturates на своём максимуме, сумма округляется и ограничена диапазоном 0–100. Default states: `quiet` `[0,30)`, `normal` `[30,55)`, `interesting` `[55,75)`, `high_attention` `[75,100]`. Пороги конфигурируемы и обязаны строго возрастать.

Reasons — стабильные machine-readable codes, например `volume_zscore_extreme`, `momentum_15m_strong_negative`, `price_above_upper_bollinger_band`, `rsi_oversold`. Они объясняют наблюдение, а не предлагают действие.

Ranking сортируется по score descending, затем по symbol для детерминированного tie-break. `stale`, `insufficient_data`, `invalid_data` или отсутствующие feature values не ранжируются.

## Paper Exchange

Paper Exchange независим от Binance, Scanner и Decision Engine. Он получает нормализованный `OrderBookSnapshot` через `MarketExecutionDataProvider`. Binance adapter вызывает только публичный `GET /api/v3/depth?limit=100` непосредственно перед simulation. Diff-depth WebSocket reconstruction и постоянное хранение books намеренно не используются.

Realistic OPEN проходит asks снизу вверх; CLOSE проходит bids сверху вниз. По фактически доступным levels рассчитываются filled/unfilled quantity, VWAP, worst price, consumed levels и depth slippage. Immediate result: `FILLED`, `PARTIALLY_FILLED` или `REJECTED`.

Costs разделены:

- bid/ask spread cost относительно midpoint;
- depth slippage: отличие VWAP от best ask/bid;
- exchange fee от фактически executed notional;
- optional adverse buffer, default 0.

Legacy model используется только для comparison или при явно включённом fallback:

```text
OPEN_LONG execution_price = P × (1 + s/10000 + l/10000)
CLOSE     execution_price = P × (1 - s/10000 - l/10000)
fee = executed_notional_RUB × fee_bps/10000
```

При realistic execution искусственные configured spread/slippage не накладываются поверх depth. Execution price равна book VWAP с optional explicit adverse buffer.

Количество при открытии: `notional_rub / (execution_price_usdt × rub_per_usdt)`. Cash уменьшается на notional и entry fee; при закрытии увеличивается на gross proceeds минус exit fee.

- realized PnL = gross close proceeds − cost basis закрытого quantity, без комиссии;
- unrealized PnL = current market value − remaining entry cost basis;
- fees учитываются отдельно в `total_fees`;
- equity = cash + reserved + current market value открытых positions;
- вся financial math и quantity используют `Decimal`;
- unrealized PnL вычисляется при чтении и не сохраняется на каждый tick.

`MONSTER_PAPER_RUB_PER_USDT` — явное fixed MVP-допущение симуляции, а не live FX feed. Не следует менять rate при открытых позициях.

Audit дополнительно сохраняет source/snapshot timestamp, best bid/ask, spread, requested/filled/unfilled quantity, VWAP, worst price, levels, раздельные costs, fill status и fallback flag. Partial fill изменяет account/position только на filled quantity; rejected fill сохраняет audit без изменения balance. Unique `command_id` сохраняет idempotency после restart.

## Deterministic Risk Engine

Risk Engine принимает только нормализованный `RiskRequest`: `intent_id`, `thesis_id`, symbol, direction/action, reference entry, optional stop/target, confidence, horizon и timestamp. `intent_id` идентифицирует одно risk decision, `command_id` обеспечивает idempotency paper execution, а `thesis_id` объединяет все запросы одной торговой идеи. Поэтому двадцать малых commands не получают двадцать независимых risk budgets.

Для нового long stop обязателен. MVP не угадывает risk distance и возвращает `REJECTED/stop_required`, если stop отсутствует. Базовый расчёт:

```text
allowed_loss_rub = equity × max_risk_per_thesis_pct − existing_thesis_risk
price_risk_fraction = abs(entry − stop) / entry
total_risk_fraction = price_risk_fraction + estimated_execution_cost_bps / 10000
risk_sized_notional = allowed_loss_rub / total_risk_fraction
approved_notional = min(request, risk sizing, position, symbol, total, cluster, cash caps)
```

Static `crypto_beta` cluster содержит текущие 12 configured spot symbols. Mapping является конфигурацией policy и позднее может быть заменён correlation adapter без изменения Risk Engine API. Defaults консервативны, но **не являются инвестиционной рекомендацией**.

Policy states:

- `NORMAL` — обычные caps;
- `REDUCED` — новый approved notional дополнительно умножается на 0.5 после 5% drawdown;
- `HALTED` — новые opens запрещены после 10% drawdown либо 2% daily loss.

Daily net PnL считается как realized PnL минус fees по risk day. High-water mark сохраняется между днями; day-start equity обновляется по policy clock. CLOSE/PARTIAL_CLOSE, для которых найдено соответствующее открытое position, разрешены даже в `HALTED`: guard для увеличения риска не может блокировать доказуемое снижение риска.

Production-like flow использует durable reservation saga:

```text
TradeIntent -> lock risk account -> revalidate paper account/positions
            -> reserve thesis/symbol/portfolio capacity -> commit audit
            -> execute only approved_notional in PaperExchange
            -> mark EXECUTED or RELEASED
```

`SELECT ... FOR UPDATE` на `risk_account_states` сериализует approvals одного account. `RESERVED` capacity учитывается до исполнения, поэтому параллельные requests не видят один и тот же свободный лимит. Если процесс падает после reservation, unresolved capacity остаётся занятым fail-safe. `risk_decisions` хранит исходный intent, amounts, policy state/version, reasons, equity и exposure snapshot; `(account_id, intent_id)` уникален. `risk_account_states` хранит HWM и границу risk day.

Low-level `POST /paper/orders/open` сохранён только как **unsafe manual diagnostic path** для прежних smoke/tests. Обычный paper flow обязан использовать `/paper/orders/risk-controlled/open`. Ни Scanner, ни Decision Engine, ни LLM не могут передать Paper Exchange собственный размер в risk-controlled path или изменить `RiskDecision`.

В replay те же policy/repository/service contracts получают отдельный session account и `ReplayRiskPortfolioProvider`; `created_at`, freshness, risk day и audit используют `SimulationClock`, а не wall clock.

Осознанные risk gaps MVP: нет автоматического reconciliation зависших reservations, dynamic rolling correlation, exchange filters, intraday timezone/calendar configuration и allocation release пропорционально partial close (risk budget консервативно удерживается до полного закрытия position).

## Deterministic Decision Engine

Decision core — pure функция над immutable `DecisionContext`. Контекст явно содержит `FeatureSnapshot`, `ScanResult`, current price, position/thesis, account/risk state и freshness. Engine не импортирует Binance, PostgreSQL, HTTP, live FeatureService и не читает wall clock. В replay `as_of` приходит только из `SimulationClock`.

Scanner используется только как attention gate: разрешены states `interesting` и `high_attention`, но score не задаёт direction. OPEN_LONG требует mandatory positive momentum и trend, а также минимум 5 из 6 групп:

1. momentum: return 5m ≥ 0.2%, return 15m ≥ 0, momentum 15m ≥ 0.4% close;
2. trend: EMA20/EMA50 ≥ 0.1%, цена выше SMA20 и SMA50;
3. volume: volume ratio ≥ 1.10 либо z-score ≥ 0.50;
4. volatility: realized 60m ≤ 1% и ATR/close ≤ 4%;
5. RSI: 52–72;
6. structure: Bollinger position 0.45–0.95 и distance from SMA20 ≤ 6%.

Высокий Scanner score при отрицательном momentum даёт WATCH, а не OPEN. Confidence — доля выполненных confirmation groups, **не вероятность прибыли**.

LONG stop определяется рынком:

```text
atr_stop       = current_price - 2 × ATR14
structure_stop = recent_20_low - 0.25 × ATR14
stop           = max(atr_stop, structure_stop)
target         = entry + 2 × (entry - stop)
partial target = entry + 1 × (entry - stop)
```

Невалидный stop запрещает OPEN. Position lifecycle имеет строгий priority: stale/invalid input → NO_ACTION; evaluation end, stop, max holding 60m, 2R target или сильная opposite structure → CLOSE; первое достижение 1R → PARTIAL_CLOSE 50%; иначе HOLD. Для позиции всегда переиспользуется исходный `thesis_id`.

`DecisionExecutionService` сохраняет audit до side effect. OPEN преобразуется в `TradeIntent` и проходит только через durable Risk reservation; approved/reduced amount не меняется. Exit сначала получает risk-reducing evaluation, затем использует paper close lifecycle. WATCH/HOLD/NO_ACTION не создают intent. Deterministic ID строится из symbol, `as_of`, policy version/snapshot и semantic input fingerprint. Audit key `(account_id, decision_id)` позволяет хранить одинаковые reproducible runs разных replay accounts.

Начиная с Phase 6.7A `decision_audits` хранит компактную immutable строку: identity,
query-поля, fingerprints и ссылки на content-addressed policy/market payload. Полный
Feature/Scanner context не теряется: он канонически сериализуется, gzip-сжимается и
сохраняется один раз по SHA-256. Точный decision context и outcome сохраняют исходные
Decimal-значения, поэтому реконструкция после restart не зависит от масштаба SQL
`NUMERIC`. Старые `legacy-v1` JSON rows остаются читаемыми.

`decision_audit_contexts` связывает account с experiment/run/member, strategy config,
Dataset и DatasetManifest fingerprints. `decision_audit_outcomes` добавляет Risk/fill
linkage append-only; исправления создаются в `decision_audit_corrections`, не заменяя
оригинал. PostgreSQL triggers запрещают UPDATE/DELETE compact history и DELETE legacy
history. NO_ACTION, WATCH, проигрышные сделки и failed experiments не фильтруются.
`decision_theses` по-прежнему сохраняет rationale, invalidation, stop/target, max
holding и originating decision.

Публичная backend-проекция истории доступна программно через `iter_history` и CLI:

```powershell
python scripts/inspect_decision_history.py --account-id REPLAY_ACCOUNT_ID --limit 100
```

Для завершённого эксперимента можно создать deterministic cold archive. Создание
архива не удаляет hot audit:

```powershell
python scripts/archive_decision_audit.py create --experiment-id EXPERIMENT_ID --output artifacts/audit/experiment.ndjson.gz
python scripts/archive_decision_audit.py verify --archive artifacts/audit/experiment.ndjson.gz
python scripts/archive_decision_audit.py sample --archive artifacts/audit/experiment.ndjson.gz --limit 3
```

Формат — deterministic gzip NDJSON (`mtime=0`, canonical JSON) плюс immutable manifest:
schema version, experiment/result fingerprints, row/run counts, compressed и raw sizes,
records fingerprint и archive SHA-256. Каждая строка содержит исходный
`DecisionAuditRecord` и public lifecycle projection. Активный experiment архивировать
нельзя; повреждение определяется до чтения.

`--automatic-baseline` запускает на каждом historical step полный loop Decision → Risk → Paper, закрывает остаточную позицию в конце evaluation и печатает decision counts, risk rejects, trades, win rate, gross/net PnL, fees, drawdown, holding time, exposure, profit factor, largest win/loss. В тот же JSON входят equal-weight buy-and-hold с теми же configured costs и no-trade baseline. Это evaluation infrastructure Phase 6, не оптимизация стратегии и не Phase 7.

## Experiment & Population Lab (Phase 6.5)

Phase 6.5 добавляет immutable/persistent `ExperimentSpec`, явные `TRAIN/VALIDATION/TEST/HOLDOUT` partitions, multi-period runs, gate diagnostics, расширенные metrics и controls, aggregate reports, изолированный Population Runner, integrity audit и консервативный Resource Governor. Baseline-v1 и его thresholds не изменены; mutation/crossover/evolution отсутствуют.

Migration head — `20260810_0008`. Основные команды:

```powershell
alembic upgrade head
python scripts/run_experiment.py --help
python scripts/inspect_experiment.py --help
python scripts/benchmark_experiment.py --sizes 1 10 50 --minutes 6
```

Короткий запуск на сохранённых candles:

```powershell
python scripts/run_experiment.py --name "baseline check" --symbols BTC/USDT `
  --period test-1d,TEST,2026-08-07T00:00:00Z,2026-08-08T00:00:00Z `
  --backfill-missing
```

Public backfill включается только явным `--backfill-missing`; HOLDOUT требует явного `--allow-holdout-final`. Production/research default — `--historical-source STREAMING_SQL --prefetch-minutes 240`; `MATERIALIZED` оставлен для небольших reference-тестов. Resume восстанавливает clock, bounded warmup, manifest и source cursor: `python scripts/run_experiment.py --resume EXPERIMENT_ID`.

Полный контракт, определения метрик, anti-cheating semantics, resource limits и ограничения описаны в [docs/EXPERIMENT_LAB.md](docs/EXPERIMENT_LAB.md).

## Проверки

```powershell
pytest
python -m compileall -q src tests migrations scripts
alembic heads
alembic upgrade head --sql
python scripts/smoke_market.py
python scripts/diagnose_trades.py --seconds 30
python scripts/soak_market.py --minutes 30
```

Unit suite использует fixed fixtures, fake provider и SQLite; Binance/PostgreSQL ей не нужны.

## Historical Replay / Backtesting Lab

Replay существует отдельно от live lifecycle:

| Режим | Market data | Execution |
|---|---|---|
| `LIVE` | текущие candles/features и public Binance depth | `LIVE_REALISTIC_EXECUTION`: walking фактического текущего snapshot |
| `REPLAY` | сохранённые закрытые OHLCV с `close_time <= SimulationClock.current_time` | `HISTORICAL_APPROX_EXECUTION`: candle open/close плюс configured spread/slippage/fee |

`HistoricalMarketDataSource` — единственная market-data dependency `ReplayEngine`. Repository adapter загружает только выбранные symbols, source, warmup и evaluation range. Затем `ReplayDataset` проверяет duplicates, ordering, minute gaps, timezone, timeframe, closed state, bounds и минимум 61 warmup candle на symbol. При critical integrity issue replay не стартует.

На каждом шаге `FeatureCalculator` получает explicit `as_of=current_time` и `now=current_time`; live `FeatureService` cache не используется. Тот же `ScannerService` ранжирует replay snapshots без изменения scoring logic. Future candles недоступны даже если физически присутствуют в dataset. Это проверяется regression tests с изменением будущей свечи и повторным расчётом исторического snapshot/scan.

`SimulationClock` поддерживает one-minute step, start/end/current time и playback speed metadata. `STEP` делает один шаг и останавливается; `FAST` проходит диапазон без реального ожидания. Обычный replay остаётся `NoOp`; automatic paper decisions включаются только явным `--automatic-baseline` и всегда проходят Risk Engine.

Каждая replay session имеет отдельный `paper_accounts.account_id`, собственные positions/transactions и строку `replay_sessions`. Сохраняются dataset range/fingerprint, symbols, config/feature/scanner versions, execution assumptions, seed, progress и timestamps. Programmatic `ReplaySession` предоставляет `advance`, `features`, `scanner`, `open_long`, `close`, `fast`, `account`, `metrics`; manual actions не зависят от Scanner.

Метрики: starting/ending equity, net PnL after fees, fees, executed exits, win/loss count, max drawdown в RUB, average gross win/loss и exposure time. Warmup доступен features, но clock, equity curve и exposure начинаются строго с evaluation `start_time`.

Historical execution не является точным воспроизведением Binance. Default использует close последней уже закрытой свечи и adverse spread/slippage; high/low не используются, чтобы не выбирать выгодную цену внутри уже известного диапазона. Архитектура допускает поздний adapter сохранённых historical bid/ask/order-book data.

## Readiness semantics

`/ready` отвечает на вопрос, может ли основной analytical pipeline вычислять актуальные features и Scanner results. Blocking conditions:

- required PostgreSQL недоступен;
- Binance provider disconnected;
- отсутствует или устарела закрытая `1m` candle хотя бы для одной required pair;
- есть unresolved critical candle gap;
- `FeatureSnapshot` имеет `insufficient_data`, `invalid_data` или отсутствующие values.

Отсутствующий или старше `MONSTER_MARKET_DATA_MAX_AGE_SECONDS` raw trade event не блокирует analytics, если candles/features свежие. Такие случаи возвращаются в `warnings` как `missing_trade_data:*` или `stale_trade_data:*`; status становится `ready_with_warnings`, но `ready` остаётся `true`.

`checks` отдельно показывает `database_healthy`, `connection_healthy`, `trade_stream_fresh`, `candles_fresh`, `critical_gaps_clear` и `features_ready`. `/market/status` содержит per-symbol `trade_stream_fresh`, `trade_stream_warning`, `candle_fresh`, `feature_state` и `analytical_ready`. Старое поле `fresh` сохранено как alias trade freshness для совместимости.

## Осознанные ограничения Phase 4B–6

- Веса и saturation thresholds эвристические, а не статистически откалиброванные.
- Correlated features могут частично учитывать одно явление несколько раз.
- Fixed thresholds зависят от market regime и могут по-разному распределять score между активами.
- Scanner работает только на `1m` и смотрит примерно на последний час.
- Universe curated вручную; нет автоматического liquidity selection.
- REST snapshot фиксирует состояние книги в момент ответа, но не моделирует latency, queue position или изменения до hypothetical matching.
- Snapshot timestamp — локальное время получения REST response; Binance depth payload даёт `lastUpdateId`, но не exchange event time.
- Симулируются только первые configured 100 levels; partial означает недостаток ликвидности в этом bounded snapshot.
- Exchange filters (`LOT_SIZE`, `MIN_NOTIONAL`), rounding, maker/taker tiers и self-impact пока не моделируются.
- Limit orders и asynchronous lifecycle отсутствуют.
- Historical OHLCV не содержит intraminute path, bid/ask depth, queue position, latency или market impact; fills являются только conservative approximation по одной цене candle.
- Manual action после закрытия candle исполняется по её open/close reference с configured costs; это не утверждение о реально достижимой Binance fill price.
- Max drawdown строится по minute step/account-action equity observations, а не по intraminute extrema.
- RUB/USDT остаётся fixed simulation rate и для replay.
- Только spot-like long, один RUB account и fixed RUB/USDT simulation rate.
- Baseline thresholds являются заранее заданной инженерной гипотезой и не оптимизированы на historical dataset.
- Только long baseline; нет pyramiding, dynamic trailing stop, regime adaptation или multi-timeframe confirmation.
- Buy-and-hold control equal-weight и использует candle reference/cost assumptions, а не исторический order book.
- Нет real orders, shorts, leverage, LLM, agents, news или Telegram.

## Phase 7.0 — Market Regime + Systemic Shock Guard

Phase 7.0 добавляет независимый deterministic shadow-sidecar над закрытыми 1m
OHLCV всех 12 symbols. Он рассчитывает market trend, breadth, correlation,
volatility, dispersion, BTC/ETH anchors и optional cross-exchange agreement, затем
выдаёт объяснимый режим рынка и systemic shock recommendation. Этот слой не
подключён к `baseline-v1`, Decision, Risk или Paper и не меняет финансовое поведение.

Read-only endpoints:

```text
GET /market/regime
GET /market/regime/history?limit=100
GET /risk/systemic-shock
GET /risk/systemic-shock/history?limit=100
```

Live расчёт выполняется не чаще одного раза в минуту, использует только закрытые
свечи и сохраняет compact content-addressed immutable audit. Недоступные данные
имеют явные состояния `MISSING`, `STALE`, `DEGRADED` или `NOT_APPLICABLE`; critical
data failure переводит guard в `UNKNOWN` с fail-closed рекомендацией. Phase 7.0
остаётся shadow-only независимо от API/config input.

Проверки и безопасный historical market-only анализ:

```powershell
pytest
python -m compileall -q src tests migrations scripts
python scripts/smoke_regime.py --seconds 75 --output artifacts/phase7_live_smoke.json
python scripts/analyze_regime_history.py --help
```

Полные определения, результаты 6h/1d/30d retrospective overlay и ограничения:
[docs/PHASE_7_0_REPORT.md](docs/PHASE_7_0_REPORT.md).

## Phase 7.5 safety lab

The local deterministic safety suite attacks market, Risk, execution, data,
finance, race/recovery and experiment-integrity boundaries without invoking real
trading or a new 30-day replay:

```powershell
python scripts/run_stress_lab.py --persist --output artifacts/phase7_5_stress_suite_persisted.json
python scripts/run_historical_stress.py --output artifacts/phase7_5_historical_stress.json
python scripts/verify_stress_audit.py
```

The runner defaults to one worker, never enables GPU, and stores compact immutable
results. Current result: 45 scenarios, 42 PASS, 2 DEGRADED, 1 NOT_APPLICABLE,
0 FAIL, and no unresolved CRITICAL/HIGH finding. See
[docs/PHASE_7_5_REPORT.md](docs/PHASE_7_5_REPORT.md),
[docs/THREAT_MODEL.md](docs/THREAT_MODEL.md), and
[docs/EXPERIMENT_PROTOCOL.md](docs/EXPERIMENT_PROTOCOL.md).

## Phase 9.1 research universe

An isolated point-in-time universe foundation provides stable identity,
venue-aware lifecycle/symbol history, explicit historical coverage,
survivorship audit, and read-only API/CLI. It is not connected to the current
12-symbol pipeline. See [docs/POINT_IN_TIME_UNIVERSE.md](docs/POINT_IN_TIME_UNIVERSE.md).

## Phase 9.2 derivatives intelligence foundation

An isolated research/shadow branch normalizes public Binance and Bybit funding,
open interest, contemporaneous spot/perpetual basis, and public liquidation
messages for the current 12-symbol universe. Point-in-time snapshots, explicit
units, provenance, cross-exchange disagreements, honest coverage denominators,
and versioned deterministic classifications are immutable and fingerprinted.

The one-shot bounded pilot is file-backed and uses no migration. It is never
started by the application lifespan and has no import edge into Scanner,
Decision, Risk, Paper, execution, or Phase 8.6. See
[docs/DERIVATIVES_INTELLIGENCE.md](docs/DERIVATIVES_INTELLIGENCE.md).

## Phase 9.3 multi-timeframe and market context

A separate research/shadow branch rebuilds UTC-aligned 1m/5m/15m/1h/4h/1d
context from existing closed 1m candles. It adds deterministic timeframe states,
alignment, breadth with explicit denominators, BTC/ETH/equal-weight relative
strength, leadership, and public USDT/USDC health. Incomplete periods remain
partial and future/forming evidence is forbidden.

The bounded pilot is file-backed, creates no migration or background task, and
has no dependency edge into the financial path. See
[docs/MARKET_CONTEXT.md](docs/MARKET_CONTEXT.md) and
[docs/PHASE_9_3_REPORT.md](docs/PHASE_9_3_REPORT.md).

## Phase 9.4 strategy research v2

Six preregistered research-only hypotheses combine Phase 9.2 derivatives and
Phase 9.3 market context without changing `baseline-v1` or the live financial
path. The historical-overlap audit found zero contemporaneous evaluable minutes,
so no financial replay was run and no shadow candidate was selected. The single
bounded sanity artifact is fail-closed and file-only. See
[docs/STRATEGY_RESEARCH_V2.md](docs/STRATEGY_RESEARCH_V2.md) and
[docs/PHASE_9_4_REPORT.md](docs/PHASE_9_4_REPORT.md).

## Phase 9.5 on-chain, whale and event intelligence

Phase 9.5 normalizes relevant public blockchain observations, effective-dated
address/entity labels, exchange/stablecoin/cross-chain flows, revisioned event
calendars and impacts, influence entities, whitepaper claims, tokenomics and
unlocks. Every evidence record has an immutable fingerprint and explicit
observation/provenance semantics. Unknown wallets remain unknown and large
transfers are not automatically whale or trading signals.

The application adds read-only routes and matching Operator CLI commands:

```powershell
.\monster.cmd onchain BTC/USDT
.\monster.cmd whales ETH/USDT
.\monster.cmd events SOL/USDT
.\monster.cmd influence BTC/USDT
.\monster.cmd tokenomics SOL/USDT
.\monster.cmd whitepaper ETH/USDT
```

Migration `20260820_0024` adds five research-only append-only tables and is not
automatically applied. No Phase 9.5 network worker starts in the application
lifespan. The bounded one-shot pilot is explicit:

```powershell
python scripts/onchain_intelligence_pilot.py
```

It uses public mempool.space/Esplora for at most one Bitcoin block and
CoinPaprika Free supply metadata for the configured 12-asset pilot, with one
worker/concurrent request, response caps, no credentials and no GPU. See
[docs/ONCHAIN_WHALE_INTELLIGENCE.md](docs/ONCHAIN_WHALE_INTELLIGENCE.md),
[docs/EVENT_INTELLIGENCE.md](docs/EVENT_INTELLIGENCE.md),
[docs/INFLUENCE_MAP.md](docs/INFLUENCE_MAP.md) and
[docs/WHITEPAPER_TOKENOMICS.md](docs/WHITEPAPER_TOKENOMICS.md).

## Phase 9.5.1 forward integrity and pump diagnostics

Phase 9.5.1 is fail-closed and must not resume Phase 8.6 until the new ledger is
explicitly reconciled. It adds append-only authoritative-N diagnostics, distinct
coverage formulas, a shadow-only closed-candle pump/dump detector, missed-event
traces and an entry-time decision-quality classifier. It does not change
baseline-v1, Scanner, Risk, Paper or execution.

Read-only commands after migration/review:

```powershell
.\monster.cmd integrity
.\monster.cmd pump
.\monster.cmd pump-history
.\monster.cmd missed
.\monster.cmd decision-quality
.\monster.cmd forward-quality
.\monster.cmd coverage-explain
.\monster.cmd daily-report
```

See [docs/PHASE_9_5_1_REPORT.md](docs/PHASE_9_5_1_REPORT.md). Migration
`20260821_0025` is never automatically applied.

### Phase 9.5.1A maintenance recovery

After an operator backup and explicit migration to `20260821_0025`, the existing
11 immutable Phase 8.6 results were bootstrapped into the Forward Trial Ledger
through a gated, dry-run-first maintenance command:

```powershell
python scripts/bootstrap_forward_integrity.py
python scripts/bootstrap_forward_integrity.py --apply --confirm APPLY_VERIFIED_FORWARD_LEDGER_BOOTSTRAP
```

The applied ledger has authoritative N=11, contiguous sequence 1..44, exact
result identity equality and a durable `BOOTSTRAP_VERIFIED` checkpoint. The
operation is idempotent and does not run at startup. Financial runtime remains
fail-closed because two Paper position projections still fail strict Decimal
reconciliation; Monster/forward collection must not be resumed automatically.
See [docs/PHASE_9_5_1A_REPORT.md](docs/PHASE_9_5_1A_REPORT.md).
