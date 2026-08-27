# Архитектура Phase 1–9.0A — Analytics, Paper, Evidence и bounded research

## Граница фаз

- Phase 1 получает, валидирует, восстанавливает и хранит публичные market data.
- Phase 2 детерминированно вычисляет признаки по закрытым OHLCV без look-ahead.
- Phase 3 ранжирует конфигурируемую вселенную по unusualness/attention, используя только `FeatureSnapshot`.
- Phase 4 симулирует вручную запрошенные spot-like long операции с persistent virtual RUB account.
- Phase 4B заменяет primary execution на on-demand public order-book depth walking.
- Phase 4C добавляет historical replay clock/dataset/session поверх тех же FeatureCalculator, Scanner и paper accounting contracts.
- Phase 5 добавляет независимый deterministic Risk Engine и единственный production-like sizing path к Paper Exchange.
- Phase 6 добавляет pure deterministic Decision policy, persistent thesis lifecycle и automatic baseline replay.
- Phase 6.5 добавляет orchestration/audit над replay: immutable experiments, partitions, population isolation, comparable reports и resource governance; Decision/Risk/Paper policy не меняются.
- Phase 8.0 добавляет независимый read-only контур публичной информации, provenance, claims/events и честные historical snapshots; торговые policy не меняются.
- Phase 8.5 добавляет строго downstream post-trade investigation и immutable experience memory; автоматического обучения нет.
- Phase 9.0A добавляет явно запускаемый downstream research sandbox над prepared evidence; влияния на торговлю нет.
- Phase 9.1.1 добавляет отдельный historical strategy research pack; он не импортируется live Scanner/Decision/Risk/Paper/Forward и не меняет их состояние.

## Phase 9.1.1: isolated alternative strategy research

```text
StreamingSQLReplayDataset -> FeatureCalculator at T -> ResearchMarketState
                                                       |-> Trend
                                                       |-> Breakout
                                                       |-> Mean Reversion
                                                       |-> Volatility Expansion
                                                       |-> Relative Strength
                                                       `-> Multi-Horizon Momentum
each isolated portfolio -> research RiskPolicy adapter
                        -> shared CandleHistoricalExecutionModel
                        -> shared exit v1
                        -> metrics / robustness / overlap -> immutable JSON
```

Все families получают один и тот же закрытый 1m point-in-time state. Production
RiskPolicy используется только как pure evaluator: reservations, database audit
и financial state не затрагиваются. Controls и accepted baseline reference
добавляются после общего прохода. Package не имеет live subscription, database
writer, private API, provider/LLM или financial authority. Полный protocol:
`ALTERNATIVE_STRATEGY_RESEARCH.md`.

Ни один слой не отправляет реальные биржевые заявки. Decision Engine задаёт только action/thesis, Risk Engine — только допустимый размер, Paper Exchange — только simulation. Phase 8.0 хранит внешнюю публичную информацию только как read-only evidence. Real orders и Telegram отсутствуют. Phase 9.0A agents являются только bounded research consumers и структурно не имеют финансовых capabilities.

## Phase 9.0A: bounded multi-agent research sandbox

Phase 9.0A.1 adds one mandatory `temporal-integrity-v1` boundary between sealed
prepared evidence and every provider call. It rejects the complete bundle on a
future dependency, live/backfill provenance violation, post-decision outcome or
integrity mismatch. Provider availability is a separate agent-readiness state
and cannot alter financial readiness. See `TEMPORAL_INTEGRITY.md`.

Phase 9.0A.2 adds a presentation-only operator projection. `monster.cli` reads
existing GET endpoints and bounded indexed Phase 8.6/source aggregates. It has
no mutation methods, exchange credentials, provider calls or financial service
dependencies. Human output and `--json` are projections of the same state; no
new database schema is introduced. See `OPERATOR_CLI.md`.

Phase 9.0A.3 adds `monster.observability`, a downstream read-only projection over
indexed immutable Decision outcome and Forward evidence. It creates bounded
session/1h/6h/24h funnel aggregates and a deterministic technical-liveness
watchdog without decompressing feature payloads. Failure is diagnostic-only and
cannot alter Decision, Risk, Paper, execution, or enrollment. There is no new
table or migration. See `DECISION_FUNNEL.md`.

Phase 9.0A.4 adds `monster.decision.live.LiveDecisionCoordinator`. It subscribes
to a dedicated post-persistence closed-candle channel owned by `MarketObserver`.
Only live WebSocket events enter that channel; startup/gap REST recovery does not.
The coordinator uses uncached `FeatureService.snapshot_at(T)` values, evaluates
the full configured universe with Scanner, and calls the existing
`DecisionExecutionService` once per durable evaluation identity. It never changes
policy thresholds, Risk authority, Paper execution, or Forward eligibility. See
`LIVE_DECISION_RUNTIME.md`.

```text
existing immutable evidence -> application EvidenceBuilder
                             -> PreparedEvidenceBundle with EVD IDs
                             -> Bull | Bear | News | Source (independent)
                             -> Skeptic -> Coordinator
                             -> immutable opinion/conclusion/audit + read-only API

Features -> Scanner -> Decision -> Risk -> Paper (no agent dependency)
```

Agent core не импортирует SQLAlchemy/storage, Paper, Risk или Decision. Только
application/CLI может сначала прочитать saved Autopsy и построить bounded bundle;
provider видит лишь его сериализованную проекцию. Prompt sections разделены,
external excerpts помечены untrusted. Strict validation блокирует executable
commands, URLs/code/SQL, invalid evidence IDs и unsupported factual claims.

Граф фиксирован шестью узлами, concurrency 1/hard max 2, budgets ограничивают
calls/tokens/output/retries/time. Completed rows append-only в migration 0020.
Runtime не вызывает агентов автоматически; agent readiness отдельно и не влияет
на `/ready`. Phase 9.0B evaluation и Phase 9.0C shadow decision отсутствуют.

## Поток данных и зависимости

```text
Binance public REST -------------------------+
                                              v
Binance public WebSocket -> MarketDataProvider -> MarketObserver
                                      |             |
                                      |             +-> live trade state / subscribers
                                      v
                                CandleService
                           validation / gaps / recovery
                                      |
                               CandleRepository
                                      |
                         SQLAlchemy -> PostgreSQL
                                      |
                                      v
                  FeatureService -> FeatureCalculator
                       |                    |
                 in-memory cache       pure indicators
                       |
                       v
                  ScannerService -> OpportunityScorer -> explanations
                       |
                       v
         accepted live closed 1m candle -> LiveDecisionCoordinator
                       |                 LIVE/readiness/temporal gate
                       v
             BaselineDecisionPolicy (pure, versioned)
                       |
              DecisionResult / TradeThesis audit
                       |
             executable action -> TradeIntent
                       |
                       v
                  Risk Engine -> Paper Exchange

Closed Candle + FeatureService + readiness     Binance public REST depth
                       |
                       +-------------------------------+
                                                       v
                       PriceQuote + normalized OrderBookSnapshot
                       |
                       v
              PaperExchange -> ExecutionCostModel
                       |
                PaperRepository
                       |
       SQLAlchemy -> paper_accounts / positions / transactions

TradeIntent + current account/positions + reference price/stop
                       |
                       v
                RiskPolicy / sizing / exposure
                       |
        SQL lock -> durable RiskDecision reservation
                       |
             approved notional only
                       v
              PaperExchange -> finalize/release reservation

Explicit public klines -> HistoricalCandleImporter -> CandleRepository
                                                       |
RepositoryHistoricalMarketDataSource -> ReplayDataset + SimulationClock
                                                       |
                         visible candles: close_time <= current_time
                                                       v
                             FeatureCalculator -> ScannerService
                                                       |
                                         DecisionReplayRunner
                                                       |
                                           Risk Engine (sim clock)
                                                       |
                                  HistoricalExecutionModel
                                                       |
                       separate replay paper account + metrics
                                                       |
                    replay_sessions metadata + paper audit
```

### Public WebSocket lifecycle

Public Binance/Bybit observation is created whenever market data is enabled,
including while the durable financial runtime is `RECOVERY_REQUIRED` or
`RECOVERY_BLOCKED_RESOURCE`. Decision, Risk-increasing execution, forward
collection, research collection and regime workers keep their existing
financial lifecycle gate. This separation avoids a circular dependency in which
market readiness waits for a WebSocket task that itself waits for `LIVE`.

The Binance analytical task and multi-exchange coordinator are retained on
`app.state`; the coordinator retains all child task references. Providers use
bounded exponential reconnect (1, 2, 4, 8, 16, 30 seconds; Bybit adds bounded
jitter). `/market/status` and `/market/multi-exchange/status` expose task state,
attempts, successful connections, disconnects, handshake failures, reconnects,
subscription/first-message timestamps and a sanitized last error. Liveness
distinguishes `START_NOT_ATTEMPTED`, `TASK_NOT_RUNNING`, `CONNECTING_FAILED`,
`RECONNECTING` and `CONNECTED`.

These transport diagnostics do not weaken readiness. A disconnected critical
Binance stream, stale candles, unresolved gaps or non-LIVE financial runtime
still prevents `/ready=true` and new risk. Bybit remains observation-only shadow
data.

Главная граница Phase 3: `monster.scanner` импортирует feature models, но не Binance provider, repository или SQLAlchemy. API сначала получает snapshots через `FeatureService`, затем передаёт их Scanner. Благодаря этому scoring тестируется как чистая детерминированная функция.

## Компоненты

- `BinanceMarketDataProvider` — единственный слой, знающий wire format Binance; trades, `kline_1m`, REST backfill.
- `MarketObserver` — lifecycle WebSocket и in-memory trade state.
- `WebSocketRuntimeDiagnostics` — process-local public transport lifecycle,
  counters, liveness classification and sanitized failures; no market payloads
  or credentials are persisted.
- `CandleService` — timestamps, forming→closed transition, freshness и gap recovery.
- `CandleRepository` — async persistence boundary; PostgreSQL implementation и in-memory fallback.
- `FeatureService` — bounded closed-candle history и latest-snapshot cache.
- `FeatureCalculator`/`features.indicators` — sequence/as-of validation и pure math.
- `ScannerService` — scoring всей вселенной, stable sorting, filtering и rank assignment.
- `OpportunityScorer` — score 0–100, state и decomposition одной пары.
- `scanner.explanations` — стабильные reason codes из тех же feature values.
- `PaperExchange` — validation, idempotency-first dispatch и mark-to-market; не импортирует Scanner или Binance execution.
- `ExecutionCostModel`/`FixedRubUsdtConverter` — pure Decimal math.
- `MonsterMarketPriceProvider` — read-only adapter к normalized candles/features/readiness.
- `BinanceOrderBookProvider` — public `GET /api/v3/depth`, normalization и local receipt timestamp; никаких signed endpoints.
- `MarketExecutionDataProvider` — Binance-neutral order-book boundary.
- `SQLAlchemyPaperRepository` — row locks и единая transaction для account, position и audit fill.
- `HistoricalCandleImporter` — explicit paginated normalized OHLCV import; никогда не запускается автоматически с live app.
- `ReplayDataset` — bounded immutable dataset, integrity report, fingerprint и hard future cutoff.
- `SimulationClock` — единственный источник текущего market time в replay.
- `ReplayEngine` — общий FeatureCalculator/Scanner на visible history; Binance не импортирует.
- `ReplaySession` — step/fast lifecycle, manual paper actions, separate account и metrics.
- `HistoricalExecutionModel` — расширяемая граница historical fills; первая реализация является OHLCV approximation.
- `ReplayFailureHook`/`ReplayParticipant` — extension points без встроенного chaos engine или trading strategy.
- `RiskPolicy` — pure deterministic sizing/caps и state transitions, без Binance/Scanner/LLM.
- `RiskService` — live/replay portfolio snapshot, hypothetical evaluation и status orchestration.
- `SQLAlchemyRiskRepository` — persistent audit, HWM/day state и serialized capacity reservations.
- `RiskControlledPaperService` — reserve → execute approved notional → finalize/release saga.
- `BaselineDecisionPolicy` — pure WATCH/OPEN/HOLD/PARTIAL/CLOSE/NO_ACTION rules over explicit context.
- `DecisionExecutionService` — единственный automated bridge Decision → Risk → Paper.
- `DecisionReplayRunner` — вызывает policy на каждом SimulationClock step и строит control report.
- `SQLAlchemyDecisionRepository` — immutable inputs/reasons, thesis и execution outcome.

## Risk Engine contract

`TradeIntent` отделяет три identity: `intent_id` — одно risk decision; `thesis_id` — одна агрегированная торговая идея; paper `command_id` — одно идемпотентное исполнение. Limits агрегируются по thesis, symbol, portfolio и static correlated cluster, а не по числу commands или positions.

OPEN_LONG требует stop ниже reference entry. Размер определяется допустимым loss с buffer execution costs, после чего ограничивается per-position, per-symbol, total gross, cluster, cash-reserve и max-open-position caps. Active `RESERVED` decisions входят во все exposures и position count. SHORT всегда отклоняется.

Daily guard использует realized PnL минус fees текущего risk day. HWM equity не сбрасывается на границе дня. States: `NORMAL`, `REDUCED` с дополнительным multiplier и `HALTED`. Daily loss/max drawdown блокируют только новый риск; найденный CLOSE/PARTIAL_CLOSE разрешается независимо от этих guards.

Atomicity реализована durable reservation saga, поскольку Risk Engine и Paper Exchange выполняют отдельные транзакции. Risk repository блокирует account risk-state row, повторно проверяет locked paper account/positions, пересчитывает exposure с активными reservations и сохраняет audit до исполнения. Затем Paper Exchange получает только `approved_notional_rub`. Успех переводит reservation в `EXECUTED`, явная ошибка — в `RELEASED`; crash оставляет `RESERVED` и блокирует capacity fail-safe. Unique `(account_id, intent_id)` обеспечивает retry/restart idempotency.

`risk_decisions` хранит исходные параметры intent, requested/approved amounts, allowed/open risk, reasons/violations, policy state/version, equity, exposure snapshot и paper linkage. `risk_account_states` хранит HWM, risk day и day-start equity. Low-level paper open остаётся только manual diagnostic escape hatch; production-like API — risk-controlled endpoint.

Live adapter mark-to-market читает Paper Exchange. Replay adapter читает отдельный replay account и current visible candle; RiskService получает `SimulationClock.current_time`, поэтому risk day/freshness/audit не используют wall clock.

Policy defaults: thesis risk 0.5%, position 10%, symbol 15%, total 40%, cluster 30%, daily loss 2%, REDUCED 5% drawdown, HALTED 10%, max 5 positions, cash reserve 20%, execution buffer 30 bps. Это engineering defaults для paper simulation, не инвестиционная рекомендация.

## Decision Engine contract

`DecisionContext` создаётся внешним adapter и целиком передаётся pure policy. В нём находятся symbol/as-of/current price, `FeatureSnapshot`, `ScanResult`, optional position/thesis, PnL/age, account/risk state и freshness. Decision module не обращается к Binance, HTTP, repositories, live services или wall clock.

Scanner state только открывает рассмотрение кандидата. Directional momentum и trend обязательны независимо от score; minimum 5/6 groups включают momentum, trend, volume, volatility, RSI и structure. Поэтому сильное отрицательное движение с `high_attention` даёт WATCH, не OPEN_LONG. Confidence равна rule-match strength и не интерпретируется как вероятность прибыли.

Stop связан с рынком: максимум из `close - 2×ATR14` и `recent20_low - 0.25×ATR14`. Если он не положителен или не ниже long reference, entry запрещён. Full target — 2R, one-time partial close 50% — 1R, max holding — 60 минут. Exit priority: evaluation end, stop, max age, 2R target, strong negative momentum+EMA/SMA structure, затем partial/HOLD. Existing position всегда использует исходную thesis и никогда не конкурирует с новым entry.

`DecisionResult` содержит deterministic ID, action, confidence, thesis, reason codes, invalidation, stop/target/max age, version, полный policy snapshot, semantic input fingerprint и immutable input snapshot. WATCH/HOLD/NO_ACTION не создают `TradeIntent`. OPEN проходит только через `RiskControlledPaperService`; exit сначала получает risk-reducing evaluation, затем вызывает paper close. Requested open notional является лишь ceiling orchestration, approved amount полностью принадлежит Risk Engine.

Identity строится из `(symbol, as_of, version, policy snapshot, input fingerprint)`. Audit использует composite `(account_id, decision_id)`, поэтому два одинаковых replay сохраняют одинаковые решения без конфликта между accounts. `decision_theses` также account-scoped. Audit пишется до execution, затем получает risk status/approved amount и paper linkage.

Automatic baseline включается только явно. `DecisionReplayRunner` после каждого visible historical step строит context, принимает решение, выполняет его через replay Risk/Paper и на evaluation end закрывает остаточный риск. Report содержит action counts, risk rejects, trades, win rate, gross/net PnL, fees, drawdown, holding, exposure, profit factor и extrema. Controls: equal-weight buy-and-hold с теми же spread/slippage/fee assumptions и no-trade cash.

## Paper Exchange contract

Paper core зависит от `PaperMarketPriceProvider`, `MarketExecutionDataProvider` и `PaperRepository`; unit tests используют synthetic books без Binance. Candle quote остаётся mark/reference price и analytical guard, но primary fill использует fresh depth. Order отклоняется при stale book/quote, disconnect, database/gap или unusable required FeatureSnapshot.

REST snapshot выбран вместо diff-depth stream: официальный depth endpoint отдаёт bounded bids/asks и `lastUpdateId`; для редких среднесрочных paper executions это проще и надёжнее, чем поддерживать sequence-correct local books 12 symbols. Full book updates не сохраняются.

OPEN проходит asks, CLOSE — bids. Depth walker детерминированно возвращает requested/filled/unfilled quantity, quote notional, VWAP, best/worst price, consumed levels и `FILLED`/`PARTIALLY_FILLED`/`REJECTED`. Partial accounting применяет только filled portion; rejected audit не меняет account.

Поддерживаются только `OPEN_LONG`, `PARTIAL_CLOSE`, `CLOSE`. Short, leverage, margin, futures, borrowing и exchange execution отсутствуют архитектурно.

Realistic execution price — VWAP реально пройденных levels плюс optional adverse buffer (default 0). Bid/ask half-spread, depth slippage, buffer и fee сохраняются отдельно. Legacy configured spread/slippage остаётся только comparison/configurable fallback. Все values используют `Decimal` и `NUMERIC(38,18)`.

Account хранит balances, cumulative realized PnL и fees. Position хранит entry price, remaining quantity, notionals, realized PnL, fees и lifecycle timestamps. Dynamic current notional/unrealized PnL/equity рассчитываются по текущей quote без tick persistence.

`paper_transactions` хранит также execution source/timestamp, bid/ask/spread, requested/filled/unfilled quantity, VWAP, worst price, levels, fill status и fallback flag. `command_id` имеет unique index и проверяется до нового depth fetch.

Account и position блокируются `SELECT ... FOR UPDATE`; balance mutation, position mutation и audit insert коммитятся атомарно. In-memory repository существует только для unit/dev при `DATABASE_REQUIRED=false`; production Phase 4 требует PostgreSQL.

## Historical Replay contract

Replay path конструктивно отделён от live data:

```text
LIVE PAPER
current normalized candle/readiness + current public depth
-> LIVE_REALISTIC_EXECUTION

HISTORICAL REPLAY
stored closed OHLCV + SimulationClock cutoff
-> HISTORICAL_APPROX_EXECUTION
```

`ReplayEngine` зависит только от `HistoricalMarketDataSource`, `FeatureCalculator`, `ScannerService` и explicit clock. Он не знает Binance, WebSocket, current depth, live FeatureService cache или `datetime.now()` как market time. At time `T`, `ReplayDataset.visible_candles` возвращает исключительно `close_time <= T`. Calculator получает одновременно `as_of=T` и `now=T`, поэтому freshness относится к simulation time.

Dataset загружается в bounded range `[start - warmup, end]`. Integrity gate проверяет closed state, exact timeframe, timezone, chronological ordering, duplicate open times, minute gaps, bounds, evaluation availability и минимум 61 warmup candle на symbol. Fingerprint строится из ordered normalized OHLCV и входит в session metadata. Future mutation tests доказывают неизменность исторических FeatureSnapshot и ranking.

`SimulationClock` начинается в evaluation `start_time`; warmup доступен индикаторам, но не добавляет steps, exposure или PnL observations. `STEP` продвигает одну минуту, `FAST` вызывает те же шаги без sleep. Default replay остаётся NoOp; `--automatic-baseline` явно включает Decision → Risk → Paper и никогда не трактует Scanner score как прямое действие.

`CandleHistoricalExecutionModel` использует только последнюю уже закрытую candle. Default reference — close; optional open также уже известен после закрытия. Buy получает adverse `spread_bps + slippage_bps`, sell вычитает их, fee применяется отдельно. High/low намеренно не выбираются. Audit source всегда `HISTORICAL_APPROX_EXECUTION`, bid/ask/depth отсутствуют, поэтому этот результат нельзя интерпретировать как восстановленный Binance fill.

Каждая session получает отдельный `paper_accounts.account_id`; live account `default` не используется. `replay_sessions` сохраняет range, symbols, полный config, config/feature/scanner versions, execution assumptions, seed, dataset fingerprint, playback metadata, progress и lifecycle timestamps. Paper positions и fills остаются в существующих атомарных tables с этим account ID.

Метрики вычисляются только из account equity observations и фактически исполненных fills: net PnL after fees, total fees, executed exits, win/loss counts, average gross win/loss, maximum absolute drawdown и exposure duration. Они не используют Scanner observations как trades.

## Universe

`MONSTER_MARKET_SYMBOLS` содержит 10–20 уникальных поддерживаемых USDT-пар. Default: BTC, ETH, SOL, BNB, XRP, DOGE, ADA, AVAX, LINK, DOT, LTC и BCH к USDT. Один список используется provider, status, FeatureService и Scanner, чтобы scopes не расходились.

Universe меняется конфигурацией, но текущий enum и Binance mapping остаются явными: неподдерживаемая пара отклоняется при startup. Автоматического liquidity discovery в Phase 3 нет.

## Feature contract

`FeatureSnapshot` содержит symbol/timeframe/timestamp, source candle times, calculated values и `DataQuality`. Готовый snapshot требует 61 непрерывную закрытую `1m` свечу. States: `ready`, `insufficient_data`, `invalid_data`.

Все вычисления применяют `close_time <= as_of`; forming/future candles исключаются. OHLCV хранится как `Decimal`, а calculator использует `float`. Standard deviation — population, realized volatility не annualized, ATR14 — simple mean true range, EMA/RSI warmup bounded параметром `MONSTER_FEATURES_HISTORY_LIMIT`.

Snapshot не сохраняется в отдельную таблицу: OHLCV остаётся source of truth, latest result кэшируется в процессе и пересчитывается при изменении последней закрытой свечи/freshness.

## Scanner contract

`ScanResult` содержит:

- `symbol`, `timeframe`, `snapshot_timestamp`;
- `score` и `rank` либо `null` для unavailable;
- state: `quiet`, `normal`, `interesting`, `high_attention`, `unavailable`;
- decomposition `momentum`, `volume`, `volatility`, `trend`, `bollinger`, `rsi`;
- ordered machine-readable `reasons` и `unavailable_reason`.

Максимумы компонентов: momentum 20, volume 20, volatility 15, trend/structure 20, Bollinger 15, RSI 10. Каждая компонента использует capped linear intensity, поэтому сумма всегда 0–100. Формулы используют абсолютную интенсивность для направления-независимого attention score; signed direction появляется только в explanation.

Default state intervals:

```text
[0, 30)   quiet
[30, 55)  normal
[55, 75)  interesting
[75, 100] high_attention
```

Пороги задаются конфигурацией и валидируются как строго возрастающие. Ranking: score descending, symbol ascending как tie-break. Rank выдаётся только available results; `min_score` применяется к ним до `limit`. Unavailable snapshots добавляются без rank, если позволяют limit/filter semantics сервиса.

Unavailable причины включают `feature_state_insufficient_data`, `feature_state_invalid_data`, `stale_feature_snapshot` и `feature_values_missing`. Scanner не пытается заполнить отсутствующие данные и не обращается к market/storage слоям напрямую.

## Persistence и API

Основная market domain table — `ohlcv_candles` с identity `(symbol, timeframe, open_time, source)`. Historical import использует отдельный source `binance_rest_history`, поэтому live и imported identities не конфликтуют. Scanner persistence не добавлялась: текущий результат дешёво воспроизводится из candles, а таблица преждевременно потребовала бы versioning формул и invalidation policy.

`replay_sessions` хранит только воспроизводимую metadata/progress, а не дублирует features или Scanner rows. Replay account/position/fill используют существующие paper tables с уникальным session account ID.

`decision_audits` использует dual-read формат. Legacy `legacy-v1` rows сохраняют прежний
JSON payload. Новые `compact-v1` rows содержат только identity/query projection,
fingerprints и ссылки; `decision_payload` у них `NULL`. Primary key остаётся
`(account_id, decision_id)`, поэтому checkpoint/resume не создаёт дубликаты.

Большие immutable блоки нормализованы в `decision_audit_payloads`:

- `POLICY` — strategy policy/config snapshot, один раз по semantic SHA-256;
- `MARKET_INPUT` — точные FeatureSnapshot и Scanner result, дедуплицированные между
  PopulationMembers, которые видят один market step;
- payload bytes — canonical JSON + deterministic gzip-6; hash включает type и schema
  version, поэтому разные semantic namespaces не сталкиваются.

`decision_audit_contexts` хранит account-level experiment/run/member и
strategy/dataset/manifest fingerprints. Небольшой per-decision context содержит только
оставшуюся input state и точные output scalars. Это позволяет полностью восстановить
старый Pydantic `DecisionAuditRecord`, проверить исходный `input_fingerprint` и не
полагаться на округлённую query-проекцию `NUMERIC(38,18)`.

Outcome не обновляет decision row: `decision_audit_outcomes` — отдельная insert-only
запись с RiskDecision, execution/fill linkage и точным fingerprinted payload.
Повтор идентичного outcome идемпотентен, иной outcome отклоняется. Исправление — новая
fingerprinted строка `decision_audit_corrections`; silent overwrite отсутствует.
PostgreSQL triggers запрещают UPDATE/DELETE compact rows и UPDATE/DELETE shared/context/
outcome/correction rows. DELETE legacy audit также запрещён; разрешён только прежний
legacy outcome UPDATE для backward compatibility.

Partitioning в Phase 6.7A намеренно не добавлено. Измерение показало, что основной
источник роста — повторяющийся JSON/TOAST, а не размер одного индекса или maintenance
window. Нормализация устраняет измеренную причину без рискованной миграции существующего
composite PK. Partitioning следует пересмотреть только после реального роста compact
таблиц, когда появится измеримая польза для archival/index maintenance.

Cold archive строится только для COMPLETED experiment с завершёнными runs. Поток
решений читается в deterministic order bounded batches и сразу пишется в canonical
gzip NDJSON; весь audit в RAM не материализуется. Sidecar manifest связывает archive с
experiment result fingerprint и checksums. Архив не является retention/delete
механизмом: hot rows остаются в PostgreSQL.

API:

- `GET /market/features` и `GET /market/features/{symbol}`;
- `GET /scanner?limit=20&min_score=0`;
- `GET /scanner/{symbol}`.
- `GET /paper/account`, `GET /paper/positions`, `GET /paper/positions/{position_id}`;
- `POST /paper/orders/open`, `POST /paper/orders/close`.
- `POST /paper/execution/compare` — read-only legacy/realistic comparison.
- `GET /risk/status`, `POST /risk/evaluate`;
- `POST /paper/orders/risk-controlled/open` — durable risk reservation и paper execution.

Ответы — JSON/Pydantic models. Scanner detail вычисляет всю вселенную, чтобы вернуть корректный cross-sectional rank выбранного symbol.

## Data quality и readiness

Market layer отклоняет malformed OHLCV, timestamps без timezone, stale/future events и регрессию closed→forming. Минутные gaps восстанавливаются через bounded REST calls.

`/ready` отражает analytical readiness, а не частоту raw trades. Его blocking checks: required PostgreSQL, connected Binance provider, свежая закрытая candle для каждой required pair, отсутствие unresolved critical gaps и готовый `FeatureSnapshot`.

Connection health, trade stream freshness, candle freshness и analytical readiness разделены явно. Старый raw trade либо его отсутствие возвращается как non-blocking warning (`stale_trade_data:*`/`missing_trade_data:*`). Поэтому при свежих candles/features ответ может иметь `ready=true` и `status=ready_with_warnings`. Stale candle, gap, disconnect или unusable feature snapshot по-прежнему дают `ready=false`.

`/market/status` показывает per-symbol trade freshness отдельно от `candle_fresh`, `feature_state` и `analytical_ready`. Это сохраняет наблюдаемость trade stream, не связывая доступность минутной аналитики с частотой сделок конкретного инструмента.

Trade duplicate diagnostics ведёт `total_trade_events`, `unique_trade_ids`, `duplicate_trade_ids` по `(symbol, trade_id)` в bounded in-memory окне без автоматической дедупликации.

## Детерминизм и тестовые инварианты

- Одинаковый snapshot даёт тот же score, components, reasons и state.
- Изменение одной feature group меняет только соответствующую score component.
- Сильный рост и падение одинакового масштаба дают одинаковую attention intensity.
- Score всегда находится в `[0,100]`.
- Tie ranks детерминированы по symbol.
- Stale/insufficient/invalid snapshots не ранжируются.
- Будущая candle не меняет исторический FeatureSnapshot и, следовательно, его score.
- Одинаковые context/policy дают одинаковые decision ID, action, reasons и thesis ID.
- Изменение будущей candle не меняет историческое решение.
- Duplicate market step возвращает существующий audit и не создаёт второй trade.
- Два одинаковых automatic replay дают одинаковую последовательность решений и financial metrics.

## Phase 6.75 multi-exchange boundary

Phase 6.75 adds a public-market-data sidecar, not a second execution venue. The
pre-existing path remains:

`Binance legacy provider -> MarketObserver -> OHLCV(source=binance) -> Features -> Scanner -> baseline-v1 -> Risk/Paper`.

The new path is:

`Binance event tap + Binance bounded REST depth + Bybit public Spot WS/REST -> venue models -> MultiExchangeMarketIntelligence -> bounded hot audit + compact immutable observations -> read-only API`.

`PublicMarketDataProvider` is the venue-aware boundary. `LegacyMarketDataProviderAdapter`
is a compatibility boundary; round-trip regression tests prove that the existing
Binance trade/candle representation is unchanged. Canonical models are `VenueTrade`,
`VenueCandle`, and `VenueOrderBookSnapshot`. Their identities include venue and
native IDs, so equal IDs from Binance and Bybit do not collide.

Bybit normalization rules:

- Spot only (`category=spot`), one-minute klines only;
- REST klines are sorted chronologically after normalization because the API returns
  them newest first;
- `confirm=true` is the closed-candle signal;
- public trade ID `i`, exchange timestamp `T`, and taker side `S` are preserved;
- an order-book snapshot resets local state; delta quantity zero deletes a level;
  `u=1` is treated as a service-side reset; duplicate update IDs are idempotent and
  regressions are rejected;
- subscription messages contain at most 10 topics, heartbeat is bounded, REST retry
  uses capped exponential backoff, and all queues/audits/windows are bounded.

Cross-exchange outputs preserve both venue observations, their source fingerprints,
freshness, spreads, quote volumes and bounded depth. Divergence is symmetric bps.
Liquidity comparison is an explicit depth ratio. Consensus states distinguish
normal/minor/significant divergence, stale data, missing venue and sanity failure.
The reference is `primary_venue_binance_no_averaging`, with an explicit Bybit fallback.
The layer cannot emit trading actions and is not injected into Features, Scanner,
Decision, Risk, or Paper services.

`/ready` includes informational `multi_exchange_shadow` data but does not use it as
a blocking condition. `/market/venues`, `/market/venues/{symbol}`,
`/market/cross-exchange`, `/market/cross-exchange/{symbol}`, and
`/market/multi-exchange/status` are read-only. A Bybit disconnect is independently
reported as `DISCONNECTED/STALE/RECOVERING` while the Binance analytical pipeline can
remain ready.

Venue health uses `venue-current-health-v2`. Process-lifetime counters
(`rest_errors`, `websocket_reconnects`, `continuity_gaps`, and rate-limit events) are
monotonic diagnostic telemetry and never become current-health conditions merely by
being non-zero. Current health is fail-closed on a disconnected WebSocket, stale or
missing market data, an active continuity gap, or a provider/rate-limit counter
increase observed during the bounded 120-second recent-error window. After the
connection and data recover, a successful order-book snapshot resolves the active
gap; once no new error is observed for the window, the venue returns to `HEALTHY`
without erasing historical counters. The status payload exposes both the cumulative
counters and `active_continuity_gap`, `last_*_at`, and `recent_*` current signals.

Historical source separation is representation-independent: the existing OHLCV
unique key includes `source`, and source-aware reads prevent venue mixing. The
multi-exchange manifest reports expected count, gaps, readiness and source fingerprint
for each venue/symbol. Historical shadow snapshots select only candles whose
`close_time <= simulation as_of`; future candle mutations therefore cannot alter a
past snapshot.

Only compact content-addressed cross-exchange snapshots are persisted. Canonical JSON
is compressed with deterministic gzip-6 (`mtime=0`) and inserted idempotently by
SHA-256 fingerprint. The in-memory hot audit and research distributions have fixed
maximum sizes. Raw order-book streams and duplicate derived snapshots are not stored.

Intentionally absent: private APIs and keys, real orders, Bybit paper execution,
futures, leverage, shorts, averaged execution prices, changes to `baseline-v1`, and
any Phase 7 functionality.

## Осознанные ограничения

- Hand-tuned weights/saturation scales не доказаны как оптимальные.
- Momentum, trend, Bollinger и RSI коррелированы; additive score может double-count одно движение.
- Volatility/volume regimes различаются между symbols; fixed scales не обеспечивают идеальную cross-asset calibration.
- Только Binance Spot, один ingestion process, `1m`, bounded history.
- Curated universe требует периодической проверки ликвидности.
- Score означает «заслуживает внимания», а не expected return, confidence или вероятность успеха.
- Paper Exchange не определяет, когда или что открывать; API command — явный внешний запрос симуляции.
- Historical replay знает только minute OHLCV: intraminute path, historical spread/depth, queue position, latency, market impact и exchange filters неизвестны.
- Approximate fill по candle reference плюс configured costs — воспроизводимое допущение, не точная историческая цена исполнения.
- Replay max drawdown имеет minute/account-action resolution и не включает неизвестные intraminute extrema.
- Risk HWM обновляется в risk checkpoints, а не на каждом market tick.
- Static cluster не оценивает rolling correlations; все 12 текущих symbols входят в один conservative crypto-beta cluster.
- Unresolved reservation требует ручного reconciliation; автоматического timeout/reaper пока нет.
- Partial close не освобождает approved thesis-risk budget пропорционально: budget удерживается до полного закрытия как conservative MVP rule.
- Fixed RUB/USDT rate — воспроизводимое MVP-допущение, не live FX oracle.
- Baseline thresholds не оптимизированы и могут давать нулевую или отрицательную доходность.
- Только long/1m baseline; нет multi-timeframe regime adaptation, pyramiding или trailing stop.
- Profit report является Phase 6 validation output, а не заявлением о статистическом edge.
- Нет real orders, shorts, leverage, LLM, agents, news или Telegram.

## Phase 6.7 bounded historical source

`HistoricalMarketDataSource` now returns a delivery-neutral
`ReplayMarketDataset`. `ReplayDataset` is the small deterministic
`MATERIALIZED` oracle. `StreamingSQLReplayDataset` is the default research path:
it reads fixed SQL chunks ordered by `open_time ASC`, immutable configured symbol
order, and source. `SimulationClock` remains the only replay clock, so every
portfolio step contains all symbols at the same `as_of` before Decision/Risk.

Before a run, a bounded sequential scan creates an immutable `DatasetManifest`:
requested/warmup bounds, per-symbol counts and first/last identities, explicit
missing ranges, per-symbol chunk SHA-256 values, the legacy-compatible aggregate
dataset SHA-256, and a manifest SHA-256. The aggregate hash incrementally hashes
the canonical normalized OHLCV representation and never uses database row IDs.
Each loaded chunk is checked against the fixed manifest. A final manifest rescan
detects mutation of an already processed chunk; either mismatch is a persistent
critical integrity failure.

The resident window covers only the feature history plus boundary chunks.
Candles with `close_time > as_of` may exist in an internal prefetched tuple but
are never returned to Feature/Scanner. Old chunks are released, while a separate
four-entry immutable LRU permits practical short-population reuse without
unbounded retention. Telemetry reports SQL reads/time, loads/releases, cache
hits, resident/peak rows, and prepare time.

Checkpoints add the dataset-manifest fingerprint and source cursor. Resume
rebuilds the rolling window from PostgreSQL and requires the reconstructed cursor
to equal the signed checkpoint cursor. Resource preflight estimates warmup,
prefetch and the bounded chunk LRU rather than the full period; RSS/CPU/disk
guards and one-worker default remain unchanged. No schema migration is required:
the fields live in the existing checkpoint JSON payload.

## Phase 6.5: Experiment orchestration

Experiment Lab расположен в `src/monster/experiment` и зависит от существующих Replay, Decision, Risk и Paper contracts, но эти слои не зависят от Experiment Lab.

```text
PostgreSQL OHLCV / public historical backfill
                    |
          immutable ReplayDataset
                    |
       +------------+-------------+
       |            |             |
  member A      member B      member N
  ReplaySession ReplaySession ReplaySession
  account A     account B     account N
       |            |             |
       +------ immutable run results ------+
                    |
       metrics / controls / gates / integrity
                    |
     aggregate report + persistent checkpoint
```

`models.py` задаёт frozen domain contracts; `runner.py` оркестрирует runs; `diagnostics.py` объясняет decision gates без tuning; `metrics.py` считает per-run и aggregate metrics; `integrity.py` изолирует anti-cheating checks; `resource.py` ограничивает workers, batches, RSS/CPU и estimated disk; `shared.py` выдаёт один immutable dataset; `fitness.py` и `survival.py` являются analytics-only foundation. SQL adapter находится в `storage/experiment.py`.

Каждый period — независимый run с явной role и dataset fingerprint. `TRAIN`, `VALIDATION`, `TEST` и `HOLDOUT` не смешиваются; overlap запрещён validation модели, а HOLDOUT CLI открывает только как explicit final exam. SimulationClock и `close_time <= as_of` сохраняют no-look-ahead.

Deterministic IDs строятся из canonical JSON и SHA-256/UUIDv5. Semantic run fingerprint включает period, immutable config fingerprints, metrics, controls, gates, integrity disposition/events и decision-sequence fingerprint. Resource/timing observations исключены из semantic identity, но сохраняются в audit. Repository-generated position IDs также не являются semantic policy input; это позволяет сравнивать изолированные accounts без потери audit linkage.

Completed runs immutable и повторно не исполняются. Pause/resource breach сохраняет run-level checkpoint; resume загружает исходный spec и сверяет фактический dataset fingerprint. Если active run был прерван до completion, он безопасно повторяется с теми же inputs и idempotent account-scoped decision IDs.

Population использует общий candle dataset, но отдельные replay accounts/repositories. Feature и Scanner сейчас рассчитываются внутри каждой ReplaySession: это сознательный correctness-first компромисс. Безопасный shared time-indexed feature/scanner cache требует отдельного immutable interface и не реализован скрыто.

Migration `20260810_0008` хранит experiments, runs, members, metrics/controls и integrity events. Feature rows не персистятся повторно. Подробные contracts, CLI и limitations находятся в `docs/EXPERIMENT_LAB.md`.

## Phase 6.6 Experiment hardening

The optimized experiment data path is:

```text
immutable ReplayDataset
        |
bounded ReplaySnapshotCache (FeatureSnapshot + ScanResult only)
        |
isolated ReplaySession / Decision / Risk / Paper state per member
        |
one-outcome-at-a-time streaming metrics and gate accumulators
        |                         |
complete SQL audit stream        compact progress + mid-run checkpoint
        |                         |
ordered semantic fingerprint     deterministic resume verification
```

Only market-derived frozen values are shared. The cache key includes all dataset,
time, feature, scanner, and history identities and the LRU has a hard entry bound.
All financial/member state remains account scoped.

`experiment_run_progress` (migration `20260810_0009`) is the small operational
read model for active runs. Checkpoints reference durable paper/decision/thesis/
Risk rows using a stable replay ID and protect them with config, dataset, clock,
accumulator, and account-state fingerprints. A mismatch is a persistent critical
integrity violation. This gives exact pause/restart/resume without loading full
decision, fill, or equity histories into Python reporting objects.

PostgreSQL candle persistence now uses atomic `ON CONFLICT DO UPDATE`; the closed
flag is monotonic. Resource soft thresholds throttle at safe boundaries, while
hard thresholds checkpoint and pause. Execution pricing is otherwise unchanged.

## Phase 7.0: market regime and systemic shock shadow sidecar

The accepted financial path remains unchanged. Phase 7.0 is a one-way observation
edge from normalized, closed Binance 1m OHLCV and optional Phase 6.75 venue
snapshots:

```text
closed OHLCV <= T ----> pure MarketRegimeEngine ----> immutable regime snapshot
                               ^                              |
optional venue snapshot <= T --+                              v
                                                    SystemicShockGuard
                                                    (hysteresis state only)
                                                             |
                                      bounded hot cache + append-only audit + API

Features -> Scanner -> baseline-v1 -> Risk -> Paper   (no Phase 7 dependency)
```

`MarketRegimeEngine` consumes normalized candles only and reuses deterministic
FeatureCalculator output. It combines a weighted BTC/ETH/universe trend, equal
weight market breadth, 60-return Pearson correlations, robust rolling volatility,
cross-sectional dispersion, and optional multi-venue agreement/liquidity. The
minimum warmup is 136 closed candles. Its public states are `BULL_TREND`,
`BEAR_TREND`, `SIDEWAYS`, `HIGH_VOLATILITY`, `TRANSITION`, and `UNCERTAIN`.

`SystemicShockGuard` combines anchor downside, breadth collapse, correlation and
volatility; live liquidity and negative-market cross-venue confirmation are
optional. Missing optional inputs renormalize weights, while missing critical
anchors or low data quality returns `UNKNOWN`. Ordinary transitions require two
confirmations and move one level at a time; recovery additionally requires minimum
dwell. Emergency `HALT` requires concurrent anchor, breadth, and correlation or
volatility evidence. Even the future disabled overlay is monotonic: it can only
reduce new risk, and never blocks `CLOSE` or `PARTIAL_CLOSE`.

At time T, both live and replay paths reject forming/future candles and venue
snapshots after T. Dataset, config, input, source, snapshot, checkpoint, and ordered
sequence fingerprints support exact replay and mutation detection. The streaming
historical runner retains at most a bounded candle window and streaming counters;
it does not retain all minute snapshots or touch trading state.

`regime_shock_observations` stores deterministic gzip-6 canonical payloads by
content fingerprint. Inserts are idempotent and PostgreSQL triggers reject UPDATE
and DELETE. `/market/regime`, `/market/regime/history`, `/risk/systemic-shock`, and
`/risk/systemic-shock/history` are read-only. `/ready` reports the sidecar with
`affects_readiness=false`; the established candle/feature analytical readiness
contract is unchanged.

Intentional exclusions are enforcement, strategy adaptation, opportunity scoring,
private APIs, real orders, futures, leverage, LLM/agents, news, Telegram, and Phase
7.5. Thresholds are versioned engineering priors and the retrospective overlay is
descriptive, not out-of-sample evidence.

## Phase 7.5: deterministic Stress and Adversarial Lab

Phase 7.5 is an offline/local safety harness. It has no dependency edge into the
live analytical or financial path:

```text
versioned StressScenario -> bounded StressRunner -> real domain components
          |                         |                    |
 scenario/config SHA-256       max_workers=1       asserted invariant
          |                         |                    |
          +------------ StressScenarioResult -----------+
                                  |
                  compact append-only PostgreSQL audit
```

`src/monster/stress` owns immutable scenario/result models, the 45-scenario
catalog, deterministic execution, invariant helpers, the bounded runner and an
in-memory audit adapter. The SQL adapter lives in `storage/stress.py`; migration
0015 adds content-addressed gzip payloads and PostgreSQL UPDATE/DELETE rejection.
Scenario, config, reproduction, result and suite fingerprints make mutation and
non-reproducible reruns visible. Actual finding severity is separate from the
criticality of the safety property being attacked.

Two financial-boundary changes are intentionally outside the harness: public
runtime manual opens are denied (test-only compatibility requires
`environment=test`), and Risk authorization binds the immutable request and fill
to RESERVED state, command/symbol/action and the approved amount ceiling. Exact
retries remain idempotent; closes that provably reduce exposure remain permitted.

The historical validator reads 196 closed Binance candles for each of 12 symbols,
copies them in memory, injects a deterministic five-candle suffix, and invokes
only Regime/Shock. It never writes source candles or calls Decision/Risk/Paper.
No Phase 7.0 thresholds were changed. Resource policy is one worker, hard maximum
two, GPU disabled, bounded resident scenarios/audit/chunks.

Research roles and anti-leakage rules are defined in `EXPERIMENT_PROTOCOL.md`;
attack surfaces, immutable laws, fixed defects and residual risks are defined in
`THREAT_MODEL.md`. Phase 7.5 adds no real-trading/private API, LLM, agents,
evolution or Phase 8 behavior.

## Phase 7.6: durable local runtime and recovery

`runtime` is an orchestration boundary above existing market and financial
components. It does not enter the deterministic strategy path:

```text
durable session -> reconcile Paper ledger + Risk approvals -> startup plan
                                                        |
public REST -> strict candle backfill -> provenance -> market-only catch-up
                                                        |
                                     readiness barrier -> LIVE -> allow new risk

Features -> Scanner -> baseline-v1 -> Risk -> Paper  (financial logic unchanged)
```

PostgreSQL records compact sessions and source cursors. Transitions, recovery
events and provenance ranges are append-only and protected from UPDATE/DELETE;
closed sessions are immutable. Paper fills remain execution truth, Risk decisions
remain reservation/approval truth, and audit tables never override balances.
Ambiguity produces `RECOVERY_REQUIRED` rather than inferred state.

Backfill is sequential (one worker, hard maximum two), exclusive-boundary aware,
idempotent, resumable from database coverage and forbidden from silently mutating
a trusted closed candle. Historical order books/raw trades are explicitly not
recoverable. Catch-up invokes only Features/Regime/Shock and cannot create Paper
trades or offline stop fills. Full contracts are in `RUNTIME_RECOVERY.md`.

## Phase 8.0: external information and provenance sidecar

External intelligence is a parallel, non-financial boundary. It has no import or
runtime dependency edge into Features, Scanner, Decision, Risk or Paper:

```text
versioned SourceRegistry -> bounded RSS/Atom collectors -> normalized documents
           |                         |                           |
     domain allowlist          SourceCursor              immutable versions
                                                                  |
             clusters + provenance -> claims -> event revisions -> as_of snapshot
                                                                  |
                                                     read-only API / timeline
```

The registry models seven source types while the live MVP enables three public
feeds. Collectors are sequential, source-isolated, HTTPS/domain/IP validated,
size/time/item/retry bounded and reject hostile XML. Cursor state makes restart
idempotent and represents bounded-feed history as `PARTIAL` rather than claiming
completeness.

Migration 0017 adds append-only evidence/audit relations plus mutable operational
cursors and health. Document identity and content hashes preserve immutable edit
versions. Exact and shingle-based near dedup form content clusters; independence
groups prevent copied reports from inflating confirmations. Claims are conservative:
unreliable semantics remain `UNSTRUCTURED_CLAIM_CANDIDATE`. Corrections create new
outcomes, statuses and event revisions instead of updates.

`MONSTER_KNOWN_AT_TIME` filters by Monster observation time; the explicitly
different `HISTORICAL_RESEARCH` mode filters by publication time. Both return
fingerprinted snapshots. The timeline exposes evidence and always leaves causal
conclusion empty. External health appears in `/ready` with
`affects_market_readiness=false` and cannot weaken established candle/feature
readiness.

The sidecar uses no LLM, agent, GPU, private API, key or order. It makes no
directional inference, strategy adaptation or causal assertion. Trade Autopsy
consumes its bounded evidence only through the Phase 8.5 downstream boundary.
Detailed Phase 8.0 contracts are in
`SOURCE_INTELLIGENCE.md`, `EXTERNAL_DATA_PROVENANCE.md` and `EVENT_TAXONOMY.md`.

## Phase 8.5: deterministic Trade Autopsy and Experience Memory

The new dependency direction is one-way and downstream:

```text
completed Paper position/fills + Decision/Risk audit + closed OHLCV
          + Regime/Shock + cross-exchange + bounded Phase-8 evidence
                                      |
                            causal-protocol-v1
                                      |
      duration-aware timeline -> market-relative metrics -> competing hypotheses
                                      |
                immutable TradeAutopsy revision + ExperienceRecord
                                      |
                         read-only API / bounded CLI

Features -> Scanner -> baseline-v1 -> Risk -> Paper  (no autopsy dependency)
```

The market benchmark is fixed at 30% BTC, 20% ETH and 50% equal-weight universe,
renormalized for missing inputs. Significant movement is versioned from a 0.50%
floor and pre-entry ATR14. MAE/MFE, post-exit path and false-breakout continuation
are post-trade diagnostics; process quality uses only entry-time evidence.

`LIVE_KNOWLEDGE`, `RETROSPECTIVE_RESEARCH` and `MARKET_ONLY` have validation
boundaries and distinct identities. Multiple hypotheses preserve evidence for,
against and missing; strengths are categorical, not causal probabilities.
`UNKNOWN`/`MULTIFACTOR_UNRESOLVED` remain first-class results.

Migration 0018 stores three compact relations: gzip TradeAutopsy revisions,
ExperienceRecords and audit events. All reject UPDATE/DELETE. Existing candles,
articles and fills are referenced by IDs/fingerprints rather than duplicated.
Repeated identical execution is idempotent; changed evidence creates a linked
revision and stale-evidence audit event.

Experience is descriptive memory only. There is no import edge from autopsy into
Features, Scanner, Decision, Risk, Paper, source reliability or config, and no
method that changes strategy from experience. Phase 9 agents, LLM, GPU, private
API and real trading are absent. Full contracts are in `TRADE_AUTOPSY.md`,
`EXPERIENCE_MEMORY.md` and `CAUSAL_PROTOCOL.md`.

## Phase 8.6: preregistered forward validation

Phase 8.6 adds a downstream evidence boundary; it does not add another decision
or execution path:

```text
sealed forward protocol + frozen financial fingerprints
                         |
live Decision -> Risk -> durable Paper OPEN_LONG fill
                         |
        exact entry-known immutable snapshot + enrollment
                         |
authoritative CLOSED position -> financial result -> LIVE_KNOWLEDGE autopsy
                         |
        milestones / interim report / bounded dataset export
```

`src/monster/forward` owns immutable models, frozen protocol fingerprints,
bounded close-to-close benchmarks, service/report logic and the observational
reconciliation coordinator. `storage/forward.py` owns compact SQL persistence;
migration 0019 adds six append-only tables and UPDATE/DELETE rejection. The
coordinator polls at a bounded interval with one worker (hard maximum two), reads
durable Paper/Decision/Risk evidence and never calls an order method.

The exact eligibility boundary is a successful live Paper `OPEN_LONG` fill with
an executed Risk reservation after `sealed_at`. The original Decision input is
the conservative as-of boundary. Recovery may reconstruct it after a crash and
marks that fact, while preserving the historical entry runtime invariant. Replay,
synthetic/manual tests, pre-seal rows, corrupt linkage and config mismatches remain
visible as exclusions. PnL and later diagnostics never decide inclusion.

Partial closes do not complete a trade. A fully closed authoritative position
creates one immutable result referencing all fills. Phase 8.5 autopsy then runs
in `LIVE_KNOWLEDGE`; failures are retained and retried. Entry source-health state
distinguishes healthy configured coverage from degraded/unavailable coverage.

The financial cohort fingerprint excludes causal/experience diagnostic versions,
so a later append-only diagnostic revision cannot silently reclassify trades.
Changing a frozen financial/source fingerprint pauses collection. No component
imports forward evidence back into Features, Scanner, Decision, Risk or Paper.

Read-only endpoints are `/forward/status`, `/forward/experiments`,
`/forward/experiments/{id}`, `/forward/trades`, `/forward/trades/{id}`,
`/forward/report`, `/forward/hypotheses`, `/forward/coverage` and
`/forward/dataset`. The CLI creates/seals/starts/pauses/inspects/reports/exports
without manual SQL. Details are in `FORWARD_EVALUATION_PROTOCOL.md`,
`FORWARD_VALIDATION.md`, `FORWARD_DATASET.md` and `PHASE_8_6_REPORT.md`.

Intentional exclusions are strategy tuning, early stopping, real trading,
private APIs, LLM, agents, GPU, external server, new 30-day replay and Phase 9.

## Phase 9.0A.5: forward coverage integrity

`observability.coverage` is a downstream, read-only projection. It combines
existing runtime sessions/transitions, immutable Decision audits, provenance
ranges and forward counts. `storage.coverage` selects only required columns and
contains no write method. No database table or migration is added.

```text
runtime sessions + append-only transitions ----> state/time interval projection
immutable live Decision audits ----------------> expected/observed 12-symbol cycles
market provenance ranges ----------------------> BACKFILLED/RECONSTRUCTED counts
forward immutable records ---------------------> N/open counts
                                      |
                         GET /operator/coverage
                                      |
                    monster.cmd coverage / n summary
```

Only complete minutes wholly inside `LIVE` create expected Decision opportunity
denominators. Offline/recovery/backfill periods cannot lower Decision coverage
and backfilled candles cannot increase LIVE coverage. Historical financial-ready
time is a labeled conservative lower bound from complete live Decision cycles
because an independent historical `/ready` time series does not exist.

## Phase 9.1: point-in-time research universe

`universe.provider -> universe.service -> universe.repository` is an isolated,
read-only research branch. Providers normalize public current metadata; the
service applies temporal knowledge rules, stable identity, lifecycle and
eligibility; storage retains immutable evidence. Snapshots are reconstructed on
demand and fingerprinted. There is no import edge into Scanner, Decision, Risk,
Paper, execution, or forward enrollment. See `POINT_IN_TIME_UNIVERSE.md`.

## Phase 9.2: derivatives intelligence foundation

`derivatives.provider -> derivatives.normalization -> derivatives.service ->
derivatives.repository` is a second isolated research branch. The provider is a
bounded, unsigned, GET-only public client shared across each pilot invocation;
the application lifespan never instantiates it. Normalized observations have
explicit spot/perpetual identity, OI units, four temporal fields, provenance,
and content fingerprints. The service selects evidence point-in-time, computes
deterministic funding/OI/basis/liquidation descriptions, preserves venue-level
values, and reports conflict without blind averaging.

The file repository is append-only/create-once and does not touch PostgreSQL.
Only the read projection is present in the API and Operator CLI. Derivatives
health is explicitly non-financial, and there is no import edge from Scanner,
Decision, Risk, Paper, execution, or forward enrollment into this package. See
`DERIVATIVES_INTELLIGENCE.md`.

## Phase 9.3: multi-timeframe and market context

`market_context.aggregation -> market_context.service ->
market_context.repository` is an isolated research projection. A bounded script
reads existing Binance 1m rows and provenance ranges, constructs UTC-aligned
complete/partial aggregates in memory, computes point-in-time context, samples
three public stablecoin prices, and writes one create-once artifact. It does not
persist another 1m series or run in the application lifespan.

The API and CLI contain only file-backed read projections. Market-context health
is separate and nonfinancial. Scanner, Decision, Risk, Paper, execution, and
forward enrollment contain no import from this package. See `MARKET_CONTEXT.md`.

## Phase 9.4: isolated strategy research v2

`strategy_research_v2.audit -> manifest -> strategies -> candidate` is a
downstream research-only branch over immutable Phase 9.2/9.3 artifacts. The
overlap audit is a mandatory gate: missing or non-contemporaneous OI, funding,
basis, timeframe, breadth, relative-strength, or stablecoin evidence produces
`NO_ACTION`; it is never imputed as neutral.

The manifest seals one config per six hypothesis families, common historical
execution economics, the existing Risk config, shared exit protocol, dataset
identity, and candidate gate before evaluation. The bounded runner cannot run
when its audit allows a financial primary experiment; conversely the current
zero-overlap audit permits only a 12-bundle functional sanity pass. Create-once
JSON artifacts are the only storage. There is no import edge into Scanner,
Decision, production Risk, Paper, execution, or Forward, and no migration or
application-lifespan task is added. See `STRATEGY_RESEARCH_V2.md`.

## Phase 9.4.1: continuous research evidence

The branch is downstream of the existing closed-candle fan-out:

`MarketObserver closed 1m -> bounded research queue -> point-in-time builder -> append-only PostgreSQL -> coverage/overlap API`.

It shares neither control flow nor imports with Scanner, Decision, Risk, Paper,
execution, or Forward. Queue overflow loses and audits research evidence rather
than blocking the observer. Market-wide breadth/stablecoin evidence is one
row/minute; symbol rows reference it. Completed 5m/15m/1h/4h/1d aggregates are
research-only and restore bounded context after restart. Source and research DB
failures are contained inside the collector. Collector health is observable but
is never a readiness input. See `CONTINUOUS_RESEARCH_EVIDENCE.md`.

## Phase 9.5: on-chain, whale and event intelligence foundation

`onchain.sources -> onchain.models/classification -> onchain.repository ->
onchain.service -> read-only API/CLI` is an isolated evidence branch. Public
adapters are only invoked by the explicit bounded pilot; application lifespan
creates no Phase 9.5 collector or network task.

Normalized observations and effective-dated entity labels are stored once and
reused for deterministic as-of projections. `observed_at <= as_of` is mandatory;
live, backfilled and reconstructed modes never collapse into one another.
Revisions append and reference superseded fingerprints. Full blockchains and
whitepapers are not copied.

Migration 0024 adds `research_intelligence_evidence`,
`research_entity_mappings`, `research_influence_entities`,
`research_project_documents` and `research_source_audits`. All reject
UPDATE/DELETE. Runtime compatibility explicitly classifies only 0023→0024 as
`NON_FINANCIAL_ADDITIVE / ONCHAIN_EVENT_INTELLIGENCE_RESEARCH_ONLY`; unknown
revisions remain fail-closed and financial fingerprints must still match.

No Scanner, Decision, Risk, Paper, execution, Forward or baseline model imports
the Phase 9.5 package. Intelligence health and coverage are independent of
financial readiness. The Telegram compatibility is storage/query compatibility
only; no Telegram UI or public product is implemented.

## Phase 9.5.1: forward integrity and shadow market expansion

`integrity` adds an append-only trial event ledger, authoritative-N projection,
durable monotonic checkpoints, explicit coverage formulas and a process-vs-market
runtime health projection. The forward collector is gated by ledger/result
identity equality and `CONSISTENT`; public market collection remains independent.

`pump` consumes only closed normalized 1m candles and emits immutable research
events. `decision_quality` consumes only frozen entry evidence; outcome is a
separate dimension. `pump.missed` records explanation traces but has no import
edge to enrollment or N. Migration 0025 adds only `research_*` tables and rejects
UPDATE/DELETE. See `FORWARD_INTEGRITY.md`, `PUMP_DETECTION.md`,
`DECISION_QUALITY.md` and `COVERAGE_METRICS.md`.
