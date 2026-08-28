# Research Trial Ledger v1

Research Trial Ledger — неизменяемый журнал исследовательских испытаний Monster. Он отделён от Decision, Risk, execution, live runtime и sealed forward experiment и не меняет финансовое поведение системы.

## Зачем нужен ledger

`ResearchTrial` фиксирует вопрос, гипотезу, данные, период, стратегию, конфигурацию, метрики и критерии успеха **до просмотра результата**. Такая preregistration не позволяет незаметно заменить гипотезу или объявить удачной метрику, которая случайно оказалась лучшей после запуска.

`DRAFT` можно исправлять. Переход `DRAFT -> SEALED` создаёт отдельный immutable manifest. После этого научно значимые поля менять нельзя: для нового вопроса, периода, dataset, config, seed или primary metric создаётся новый trial. Обратного перехода и «unseal» нет.

Lifecycle:

```text
DRAFT -> SEALED -> RUNNING -> COMPLETED
              \-> INVALIDATED
                         ^
RUNNING ----------------/
```

`SCIENTIFIC` trial можно seal только на clean Git working tree. `DEVELOPMENT` разрешён на dirty tree для технической проверки, но sealed manifest получает `NON_SCIENTIFIC` и не является научным evidence.

`INVALIDATED` означает, что trial сохранён, но его вывод нельзя использовать как подтверждение гипотезы. Причина и детали добавляются в журнал; manifest, события и уже существующий result не удаляются.

## Артефакты и проверка

По умолчанию каждый trial хранится в `artifacts/research_trials/<trial_id>/`:

- `draft.json` — текущая draft-проекция;
- `sealed.json` — создаваемый один раз manifest;
- `events.jsonl` — append-only lifecycle с SHA-256 hash chain;
- `result.json` — отдельный immutable результат.

Canonical fingerprints строятся `monster.common.fingerprint.fingerprint`: порядок JSON-ключей и форматирование не влияют на hash. Runtime duration, CPU/RAM и локальный путь не входят в scientific fingerprint.

`verify` пересчитывает manifest/result/event hashes, проверяет links между ними и допустимость state transitions. Изменение старой строки `events.jsonl` повреждает цепочку.

Repository имеет локальный `SINGLE_WRITER` контракт. Atomic lock-directory не позволяет двум процессам одновременно выполнить transition одного trial. Если процесс погиб внутри записи, оставшийся lock блокирует новые mutations и `verify` сообщает `WRITER_LOCK_PRESENT`; удалять такой lock можно только после ручной проверки artifacts. JSON manifests пишутся через unique temporary file, `flush`/`fsync` и atomic replace. JSONL append также использует `flush`/`fsync`; оборванная последняя строка не проходит validation.

Artifact verification намеренно portable и не требует Git repository. Отдельная environment verification сравнивает текущие HEAD и working tree с sealed code state. `SCIENTIFIC` trial перед `start` обязательно требует тот же commit и clean tree; `DEVELOPMENT` остаётся `NON_SCIENTIFIC` и может запускаться в несовпадающем окружении.

## CLI

```powershell
python scripts/research_trial.py create --input trial.json
python scripts/research_trial.py inspect TRIAL_ID
python scripts/research_trial.py seal TRIAL_ID
python scripts/research_trial.py start TRIAL_ID
python scripts/research_trial.py complete TRIAL_ID --primary-value "12.5" --secondary '{"max_drawdown":"0.08"}'
python scripts/research_trial.py invalidate TRIAL_ID --reason DATA_QUALITY --details "candle gap"
python scripts/research_trial.py verify TRIAL_ID
python scripts/research_trial.py verify TRIAL_ID --environment
python scripts/research_trial.py list
```

Команды печатают JSON. `verify` возвращает exit code `0` для valid и `2` для invalid ledger; остальные ошибки возвращают `1`.

Для воспроизведения нужны `code_commit`, dataset reference/fingerprint, config/config fingerprint, protocol version и master seed из `sealed.json`, а затем referenced result artifacts.

## Пример будущего Randomness Trial

```json
{
  "title": "Matched random-entry control",
  "research_question": "Does baseline-v1 beat matched random entry?",
  "hypothesis": "baseline-v1 beats matched random entry",
  "category": "RANDOMNESS",
  "strategy_id": "baseline-v1",
  "strategy_version": "baseline-v1",
  "universe": ["BTC/USDT", "ETH/USDT"],
  "period_start": "2026-01-01T00:00:00Z",
  "period_end": "2026-02-01T00:00:00Z",
  "dataset_reference": "replay-manifest:<id>",
  "dataset_fingerprint": "<64-character SHA-256>",
  "config": {"control": "matched_random_entry", "simulation_count": 5000},
  "primary_metric": "net_pnl_after_costs",
  "secondary_metrics": ["max_drawdown", "profit_factor"],
  "success_criteria": "baseline percentile >= 95",
  "failure_criteria": "baseline percentile < 95",
  "protocol_version": "randomness-challenge-v1",
  "master_seed": 20260827,
  "evidence_class": "SCIENTIFIC"
}
```

Это только preregistration-пример: ledger не реализует и не запускает Randomness Challenge, Monte Carlo или торговую стратегию.
