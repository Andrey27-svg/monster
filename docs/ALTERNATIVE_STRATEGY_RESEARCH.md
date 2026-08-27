# Phase 9.1.1 — Alternative Strategy Research Pack v1

## Назначение и граница

Phase 9.1.1 — отдельный exploratory research-контур. Он сравнивает фиксированные
entry-гипотезы на historical replay и не импортируется Scanner, Decision, Risk,
Paper, execution или Forward runtime. Результаты не создают live Paper trades,
не изменяют `baseline-v1` и не входят в Phase 8.6.

```text
immutable historical dataset
  -> one shared point-in-time feature pass
  -> six deterministic ResearchStrategy implementations
  -> isolated in-memory portfolios
  -> common RiskPolicy adapter + common historical execution + shared exit v1
  -> immutable comparison artifact
```

GPU, LLM, private exchange API, real orders, parameter search, population и
evolution запрещены. PostgreSQL используется только как read-only источник
нормализованных свечей; новой таблицы и Alembic migration нет.

## Общий контракт и temporal integrity

Каждая стратегия имеет immutable config, version, family, required features,
SPOT/1m support, warmup и SHA-256 fingerprint. На вход поступает только
`ResearchMarketState(as_of=T)` с закрытым `FeatureSnapshot`, prior-only range и,
где требуется, benchmark, рассчитанным в тот же момент T. Возможные решения:
`WATCH`, `OPEN_LONG`, `HOLD`, `PARTIAL_CLOSE`, `CLOSE`, `NO_ACTION`.

Контракт fail-closed отклоняет forming candle, future snapshot/benchmark,
несовпадающий symbol/timeframe и stale/insufficient feature state. Breakout
high/low использует только 20 свечей до текущей. Benchmark relative strength —
среднее point-in-time return BTC и ETH. Все вычисления используют существующий
`FeatureCalculator` и `temporal-integrity-v1`.

## Preregistered hypotheses

До просмотра результата зафиксирован ровно один config на family:

| Strategy ID | Условие входа, сокращённо |
|---|---|
| `trend-following-v1` | положительные 15m/60m returns, EMA/SMA trend, volume confirmation, volatility cap |
| `range-breakout-v1` | close выше prior 20 high, сжатый prior range, volume и volatility expansion |
| `mean-reversion-long-v1` | lower Bollinger extreme, RSI ≤ 30, отрицательное SMA20 deviation/5m return, volatility cap |
| `volatility-expansion-long-v1` | рост 15m realized volatility, ATR/volume expansion и положительное направление |
| `relative-strength-v1` | положительное превышение над BTC/ETH benchmark на 15m и 60m |
| `multi-horizon-momentum-v1` | согласованные положительные 5m/15m/60m returns и momentum |

Полные численные значения и fingerprints находятся в preregistered
`manifest.json`. После появления результата configs не меняются и replay не
перезапускается. Regime router не добавлен: смешивание router и entry-family в
первом сравнении ухудшило бы интерпретируемость.

## Общая финансовая реальность

Все стратегии получают одинаковые initial capital/RUB conversion, existing
`CandleHistoricalExecutionModel`, costs, pure adapter существующего RiskPolicy и
shared exit. Initial stop — максимум из `close - 2*ATR14` и
`recent20low - 0.25*ATR14`; далее +1R half, +2R full, stop или max hold 60 минут.

Исторического order book нет, поэтому используется принятый
`HISTORICAL_APPROX_EXECUTION` OHLCV fallback. Spread/slippage уже включены в
execution prices; commission отдельно уменьшает net и не вычитается дважды.

## Dataset, controls и metrics

Development sample: 2026-07-09 00:00 UTC — 2026-08-08 00:00 UTC, 12 SPOT
symbols, 1m, 500-candle warmup. Streaming SQL читает bounded 240-minute chunks
и сверяет их с immutable manifest. Один общий проход питает все families.

Controls: cash, equal-weight Buy & Hold с теми же costs и неизменённый accepted
`baseline-v1` reference с того же периода/dataset. Baseline не гоняется повторно;
aggregate/per-symbol значения берутся из принятого Phase 6.7A/7.0 результата.
Недоступная в старом compact summary разбивка baseline по thirds маркируется
unavailable.

Сохраняются capital/PnL/return, trades, win rate, gross profit/loss, fees,
spread/slippage, turnover, PF, average win/loss, отдельные gross expectancy и
net expectancy after costs, drawdown, exposure, holding periods, trades/day,
rejections, return/drawdown, cost/gross profit, profitable-symbol share и
concentration. Есть scopes по 12 symbols и chronological thirds, а также exact
entry Jaccard overlap.

Verdict (`PROMISING`, `MIXED`, `WEAK`, `REJECT`) — только исследовательская
эвристика. Даже `PROMISING` не означает production-ready и не доказывает edge.
30 дней — development sample; multiple hypotheses создают data-snooping risk.
Кандидату потребуется preregistered unseen-period validation, multiple-testing
protection и только затем shadow/forward validation.

## Resource policy и запуск

Оценка: 524,400 normalized candles включая warmup, 43,200 evaluation steps,
около 11,520 peak resident candles, до 250 MiB RSS и 15–25 минут. Policy: один
worker, GPU disabled, hard RSS 512 MiB, output 64 MiB, disk reserve 10 GiB.

Explicit one-time command:

```powershell
.venv\Scripts\python.exe scripts\run_strategy_research.py --confirm-bounded-run
```

Сначала создаётся immutable `artifacts/phase9_1_1/manifest.json`, затем один
`comparison.json`; существующий файл не перезаписывается. Operator CLI только
читает последний результат и никогда не запускает replay:

```powershell
.\monster.cmd research-strategies
.\monster.cmd research-strategies --json
```
