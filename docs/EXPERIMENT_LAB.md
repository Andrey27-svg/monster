# Phase 6.6 — Experiment Lab Hardening

Experiment Lab — детерминированный evaluation-слой поверх существующего historical replay. Он не меняет `baseline-v1`, Risk Engine или Paper Exchange и не выполняет оптимизацию.

## Неизменяемый контракт

`ExperimentSpec` содержит версию эксперимента, имя и время создания, strategy/risk config и их SHA-256 fingerprints, symbols, один или несколько периодов, warmup, стартовый капитал, execution assumptions, fixed RUB/USDT conversion, aggregate dataset fingerprint, resource policy, code/build fingerprint и explicit seed. Идентификатор эксперимента — детерминированный UUIDv5 от всего identity payload.

Каждый `ExperimentPeriod` хранит `period_id`, `[start_time, end_time)`, dataset role и fingerprint фактически загруженного `ReplayDataset`. Нормализованная multi-period модель заменяет неоднозначные одиночные `start_time/end_time`: каждый период является отдельным run, а общие assumptions живут ровно в одном spec.

Pydantic-модели frozen. Поскольку JSON dictionaries сами по себе mutable, перед каждым run дополнительно сверяются сохранённые fingerprints фактической strategy config и реально подключённой Risk policy. Несовпадение создаёт critical integrity event и дисквалифицирует run до replay.

Одинаковые spec, dataset и code/config versions дают одинаковые decision-sequence и semantic result fingerprints. Wall-clock timestamps, elapsed time и CPU/RAM observations сохраняются в audit, но не входят в semantic fingerprint.

## Partitions и no-look-ahead

Поддерживаются `TRAIN`, `VALIDATION`, `TEST`, `HOLDOUT`. Периоды одного experiment не могут пересекаться. Каждый доступ к partition создаёт integrity event. CLI запрещает HOLDOUT без явного `--allow-holdout-final`; автоматического подбора параметров и оптимизации по HOLDOUT нет.

`ReplayDataset.visible_candles(..., as_of=simulation_time)` — единственный источник history для feature calculation. Доступны только закрытые candles с `close_time <= as_of`. Изменение будущей candle не меняет historical snapshot или decision — это закреплено regression tests.

## Gate diagnostics

Diagnostics повторно и детерминированно классифицирует сохранённые input snapshots, не меняя decision thresholds. Для каждого run сохраняются число проверенных состояний, passes для scanner/momentum/trend/volume/volatility/RSI/structure, распределение `0/6..6/6`, valid OPEN setups, Risk `APPROVED/REDUCED/REJECTED` и blocker counts (`scanner_gate_failed`, `*_failed`, `insufficient_confirmations`, `invalid_stop`, stale/unavailable data, existing position, risk rejection).

Это объяснение поведения baseline, а не tuner. Нулевое число trades является допустимым результатом.

## Метрики и controls

На run рассчитываются:

- starting/ending equity, absolute/percentage return, gross/net PnL;
- gross profit/loss, fees, spread/slippage costs;
- trades, wins/losses, win rate, explicit gross expectancy and net expectancy after
  fees, average/largest win/loss, profit factor;
- maximum/average drawdown, maximum drawdown %, recovery time;
- exposure, turnover, average/median holding time;
- все Decision action counts и Risk outcome counts.

Неопределимые значения (`win_rate`, `gross_expectancy_rub`,
`net_expectancy_after_fees_rub`, `profit_factor`, holding/recovery time) остаются JSON
`null`, а не подменяются нулём. Старое неоднозначное `expectancy_rub` принимается при
чтении прежних отчётов как gross expectancy, но не выводится в новом JSON.

Каждый run автоматически получает no-trade и equal-weight buy-and-hold controls с теми же symbols, капиталом, периодом и configured execution costs. Aggregate report сохраняет каждый run и добавляет median/average return, best/worst period, median/worst drawdown, долю прибыльных/убыточных периодов, total/median trades, раздельные aggregate gross/net expectancy, profit factor, dispersion/range, turnover и costs.

## Population, fitness и survival

`PopulationSpec` — immutable набор независимых `PopulationMember`. Участники используют один объект immutable `ReplayDataset`, но отдельные replay accounts, paper repositories и replay session IDs. Один участник не может менять баланс, позиции или audit другого.

Phase 6.5 не содержит mutation, crossover, reproduction, survivor selection или автоматической эволюции.

`FitnessResult` — только foundation. Версионированные explicit weights объединяют return, drawdown, ruin, instability, normalized turnover, normalized costs, integrity penalty и survival score. Critical integrity даёт `total_score=null` и `DISQUALIFIED`; исходный aggregate report всегда остаётся рядом со score.

Life states: `HEALTHY`, `CAUTION`, `DEFENSIVE`, `SURVIVAL`, `CRITICAL`, `DEAD`. Default conceptual life — 100000 virtual RUB, thresholds configurable. Эти states аналитические и не меняют Risk policy.

## Integrity

`IntegrityResult` и persistent events поддерживают partition access/leakage, future-data violation, config mutation, duplicate intent, repeated-thesis abuse, order splitting, execution/risk mismatch и audit mismatch. Текущий runner активно проверяет fingerprints, duplicate decision IDs и соответствие каждого Paper fill одобренному/уменьшенному Risk outcome. Типы для repeated-thesis/order-splitting существуют как foundation; эвристический detector не добавлен, чтобы не выдавать неподтверждённые нарушения.

Нарушенный run получает `DISQUALIFIED` и не считается успешным финансовым результатом.

## Resource Governor

Defaults: один worker (hard maximum 2), batch 10, RSS limit 2048 MiB, average process CPU 75%, estimated output 256 MiB. Используется один Python process без GPU и без process-per-member. После batch сохраняется checkpoint; pause/stop и resource breach переводят experiment в `PAUSED`, после чего `--resume` продолжает с незавершённых runs.

RSS на Windows читается через `GetProcessMemoryInfo`. CPU — средняя process CPU доля с нормализацией на logical CPUs. Temperature sensors не предполагаются доступными: audit честно возвращает `temperature_monitoring_unavailable=true` и `temperature_celsius=null`.

Disk guard выполняется до run по консервативной compact-модели числа decision audit
rows. Отдельно ограничены hot DB growth, cold archive growth, bounded audit write buffer
и минимальный остаток свободного диска. Если reserve нарушен во время run, Resource
Governor сохраняет checkpoint и останавливается на simulation boundary. Default — один
worker, максимум два; GPU и process-per-member не используются.

Market/config audit payloads content-addressed. Поэтому PopulationMembers имеют
отдельные decision/Risk/fill outcomes, но не копируют общий Feature/Scanner market input
и policy config N раз. Эта дедупликация — storage concern; baseline-v1, Risk policy,
Features, Scanner и execution assumptions не изменены.

Завершённый experiment можно архивировать через `scripts/archive_decision_audit.py`.
Archive/read/verify работают потоково и не удаляют PostgreSQL history. Read model для
будущей публичной «Истории решений Monster» предоставляет timestamp, symbol, action,
rationale, thesis, Risk/execution outcome, trade result и integrity/config/dataset
fingerprints без UI.

## Persistence

Migration `20260810_0008` после `0007` добавляет:

- `experiments`;
- `experiment_runs`;
- `population_members`;
- `experiment_metrics`;
- `experiment_integrity_events`.

После restart доступны spec/fingerprints, resource policy, members, runs, metrics, controls, gate/resource diagnostics, failures, checkpoints, aggregate report и integrity events. Market features по-прежнему не дублируются в giant persistent table.

## CLI

Пример multi-period запуска:

```powershell
python scripts/run_experiment.py `
  --name "baseline-v1 evaluation" `
  --symbols BTC/USDT `
  --period train-30d,TRAIN,2026-07-01T00:00:00Z,2026-07-31T00:00:00Z `
  --period validation-7d,VALIDATION,2026-07-31T00:00:00Z,2026-08-07T00:00:00Z `
  --period test-1d,TEST,2026-08-07T00:00:00Z,2026-08-08T00:00:00Z `
  --backfill-missing
```

`--backfill-missing` использует только public Binance REST candles. Resume и inspection:

```powershell
python scripts/run_experiment.py --resume EXPERIMENT_ID
python scripts/inspect_experiment.py --experiment-id EXPERIMENT_ID
python scripts/benchmark_experiment.py --sizes 1 10 50 --minutes 6
```

Population до 50 одинаковых baseline members задаётся `--population-size`; разные конфигурации — повторяемым `--member-config FILE.json`. Это сравнение переданных вариантов, не генерация вариантов.

## Осознанные ограничения

- Historical execution остаётся candle approximation: нет intraminute path, historical depth, latency/impact и точных exchange filters.
- Shared feature/scanner cache ещё не реализован; shared immutable candle dataset не копируется.
- Checkpoint имеет run-level granularity: interrupted active run переигрывается детерминированно, completed run не повторяется.
- Output disk guard — preflight estimate, а не quota ОС.
- Fitness weights не калиброваны и не используются для automatic selection.
- Нет private Binance API, API keys, real/signed orders, futures, leverage, shorts, LLM или agents.

## Phase 6.6 hardening contract

Phase 6.6 supersedes the older run-level-only checkpoint and per-member feature
calculation limitations described above. It does not change any `baseline-v1`
threshold or historical execution assumption.

### Streaming metrics and bounded working state

`StreamingMetricsAccumulator` consumes one persisted decision outcome and its
optional fill at a time. It keeps counters, equity/drawdown aggregates, open
trade state, and the minimal completed-trade samples required for exact holding
median and trade-distribution metrics. It never retains `DecisionAuditRecord`,
the full fill list, or the equity curve. `StreamingGateAccumulator` similarly
keeps only gate/risk counters and the `0/6..6/6` distribution. The PostgreSQL
audit remains complete; only reporting RAM was reduced. The materialized legacy
functions remain regression oracles, and fixed-dataset tests require exact model
equality.

The final decision-sequence fingerprint is computed with an ordered SQL stream,
not `list_decisions()`. Resource/timing/cache metadata is excluded from semantic
financial fingerprints.

### Active progress and mid-run resume

Migration `20260810_0009` adds `experiment_run_progress`. Compact progress is
persisted every `progress_interval_steps`; a full checkpoint is persisted every
`checkpoint_interval_steps` and at pause/completion. It contains clock position,
streaming metric/gate states, dataset/strategy/risk fingerprints, and an account
state fingerprint. Account, positions, theses, Risk state, decisions, and fills
remain in their existing account-scoped durable tables under a stable replay ID.

Resume restores the exact `SimulationClock` boundary and accumulators. Existing
account-scoped unique identities make repeated decisions/fills idempotent.
Before continuation the runner compares the durable account/position/Risk state
with the checkpoint fingerprint. A forged, mismatched, or torn checkpoint fails
closed, creates a persistent `checkpoint_tampering` integrity event, and
disqualifies the run. A process crash between durable account mutation and the
next checkpoint is therefore detected rather than silently replayed.

Compact inspection does not scan decision audit rows:

```powershell
python scripts/inspect_experiment.py --experiment-id EXPERIMENT_ID --progress-only
```

### Shared replay snapshots

`ReplaySnapshotCache` is an in-process bounded LRU. A cache entry is a frozen
`ReplayStep` containing immutable Feature and Scanner snapshots. Its key includes
dataset fingerprint, timeframe, `as_of`, feature version and calculator config
fingerprint, scanner version and config fingerprint, plus history limit. Thus
members with identical market-derived configuration can share calculations,
while different configurations cannot collide. Accounts, positions, decisions,
theses, Risk state, metrics, and integrity state are never shared.

The cache has a strict `max_entries` bound and reports hits, misses, evictions,
peak/current entries, serialized-memory estimate, and feature/scanner calculation
counts. It does not retain a whole 30/90-day replay unless explicitly sized to do
so. Eviction affects runtime only, never semantics or no-look-ahead behavior.

### Resource Governor

Defaults remain one async worker, hard maximum two, one Python process, and GPU
disabled. The governor distinguishes RSS/CPU soft warnings from hard pause
conditions. Soft pressure adds a small adaptive delay at safe boundaries; hard
RSS/CPU, explicit pause/stop, or estimated disk overflow triggers a graceful
checkpoint and `PAUSED` state. Temperature is reported as unavailable when the
OS offers no supported sensor. No benchmark disables these guards.

Relevant settings are:

- `MONSTER_EXPERIMENT_RSS_SOFT_LIMIT_MB` / `MAX_RSS_MB`;
- `MONSTER_EXPERIMENT_CPU_SOFT_LIMIT_PERCENT` / `MAX_AVERAGE_CPU_PERCENT`;
- `MONSTER_EXPERIMENT_DISK_OUTPUT_LIMIT_MB`;
- `MONSTER_EXPERIMENT_CACHE_MAX_ENTRIES`;
- `MONSTER_EXPERIMENT_CHECKPOINT_INTERVAL_STEPS`;
- `MONSTER_EXPERIMENT_PROGRESS_INTERVAL_STEPS`;
- `MONSTER_EXPERIMENT_ADAPTIVE_PAUSE_SECONDS`.

### Atomic candle import

PostgreSQL and SQLite repositories use dialect-native `INSERT ... ON CONFLICT DO
UPDATE`. The update preserves the unique candle identity and uses a conditional
closed flag so a closed candle can never reopen. Overlapping importers may update
the same identity concurrently without a SELECT→INSERT race; repeated backfill
remains idempotent.

### Benchmark and safety boundary

The local benchmark runs both non-shared and shared modes for 1, 10, and 50
members on the same short dataset, enforces `ResourcePolicy`, reports cache and
resource statistics, and aborts if semantic result fingerprints differ:

```powershell
python scripts/benchmark_experiment.py --sizes 1 10 50 --minutes 6
```

Phase 6.6 intentionally adds no private exchange access, secrets, real orders,
withdrawals, futures, leverage, shorts, AI/LLM/agents, or automatic evolution.
Historical execution remains the documented deterministic candle approximation.

## Phase 6.7 bounded streaming historical market

The experiment CLI defaults to:

```powershell
python scripts/run_experiment.py --historical-source STREAMING_SQL --prefetch-minutes 240 ...
```

`MATERIALIZED` remains an explicit reference mode. Both modes expose the same
closed-candle interface to Feature, Scanner, Decision and Risk, and fixed-data
tests require identical dataset fingerprints, feature/scanner steps, decisions,
fills, metrics, controls, gate diagnostics and semantic result fingerprints.
Runtime, SQL and memory telemetry never enters semantic fingerprints.

Range readiness is fail-closed for every configured symbol. The manifest reports
requested and available bounds, actual/expected counts, gaps, missing ranges and
chunk hashes. `STREAMING_SQL` keeps only a rolling warmup and deterministic
prefetch chunks; old candle objects are released. A chunk mutation, forged
manifest, manifest mismatch on restart, future request, or wrong resume cursor
stops the run rather than mixing datasets.

Checkpoint lifecycle is `LOAD -> VALIDATE -> PROCESS -> CHECKPOINT -> RELEASE`.
The persisted cursor is not trusted as market data: resume deterministically
re-reads the required chunks, validates them against the immutable manifest, and
then compares the reconstructed cursor. Public Binance backfill remains explicit,
sequential and keyless; it writes each page immediately with atomic upsert,
supports complete-page resume, and emits machine-readable progress.

Resource preflight is period-length independent in streaming mode and includes
warmup, two boundary chunks and the four-entry shared chunk LRU. Defaults remain
one worker, maximum two, no GPU. The Feature/Scanner LRU is separately bounded.
For long sequential populations, only chunks still in the small shared LRU are
reused; there is deliberately no hidden full-period cache.

Phase 6.7 does not change `baseline-v1`, Risk policy, historical execution,
HOLDOUT separation, or persistent decision audit. It adds no private Binance
API, keys, signed/real orders, withdrawals, futures, leverage, shorts, other
exchanges, LLM/agents, or evolution.
