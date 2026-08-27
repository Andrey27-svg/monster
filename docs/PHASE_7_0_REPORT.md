# Phase 7.0 — Market Regime + Systemic Shock Guard

## 1. Verdict

**DONE.** Детерминированный multi-asset слой режима рынка и systemic shock guard реализованы в shadow mode. Он наблюдает рынок, сохраняет аудит и даёт рекомендации, но не меняет решения, риск, paper fills или `baseline-v1`. Phase 7.5 не начат.

## 2. Changed files

- Новый пакет `src/monster/regime`: `config.py`, `models.py`, `indicators.py`, `engine.py`, `shock.py`, `overlay.py`, `repository.py`, `service.py`, `replay.py`.
- Интеграция: `common/config.py`, `api/app.py`, `storage/models.py`, `storage/regime.py`, `.env.example`.
- Миграция: `migrations/versions/20260811_0014_regime_shock_observations.py`.
- Операционные сценарии: `scripts/analyze_regime_history.py`, `scripts/smoke_regime.py`.
- Тесты: `tests/regime/*`, `tests/storage/test_regime_repository.py`.
- Документация: `README.md`, `docs/ARCHITECTURE.md`, `ROADMAP.md`, этот отчёт.

## 3. Migration / Alembic head

Head: `20260811_0014`. Миграция применена к реальному PostgreSQL. Таблица `regime_shock_observations` содержит компактный gzip payload и query-проекцию. PK по content fingerprint обеспечивает идемпотентную вставку; PostgreSQL trigger запрещает `UPDATE` и `DELETE`. Реальная попытка `UPDATE` была отклонена, все 11 строк остались на месте.

## 4. Tests count

Полная suite: **267 passed**. Из них 29 тестов прямо относятся к Phase 7.0. `python -m compileall -q src tests migrations scripts` завершился без ошибок. Покрыты формулы, состояния, hysteresis, recovery, no-look-ahead, malformed/stale/missing data, checkpoint/resume, mutation detection, persistence и полная финансовая изоляция.

## 5. Market Regime architecture

Основной путь не изменён:

`Binance OHLCV -> Features -> Scanner -> Decision baseline-v1 -> Risk -> Paper`.

Новый независимый sidecar:

`closed Binance OHLCV + optional cross-exchange snapshot -> MarketRegimeEngine -> SystemicShockGuard -> bounded cache/immutable audit/read-only API`.

Engine — чистый расчёт над нормализованными закрытыми 1m candles. Stateful только guard, потому что hysteresis требует помнить предыдущее состояние; его состояние checkpointable.

## 6. Формулы и inputs

- Symbol trend — среднее четырёх ограниченных `tanh`-компонентов: return 15m, return 60m, distance close/EMA20 и EMA20/EMA50.
- Market trend = `0.30 × BTC + 0.20 × ETH + 0.50 × median(universe)`.
- Breadth (ширина рынка) — равновесное среднее направлений positive returns 5/15/60m, above/below EMA20/50 и долей сильного momentum.
- Correlation — медианная Pearson correlation минутных returns за 60 минут к BTC и между всеми доступными парами.
- Volatility — медианная по символам 15m realized volatility, сравненная с медианой предыдущих 120 окон; `volatility_score = clamp((ratio - 1) / 2)`.
- Dispersion — median, MAD, IQR и максимальное абсолютное отклонение 15m returns. MAD — медианное абсолютное отклонение, устойчивое к выбросам.
- Cross-exchange agreement = `1 - clamp(divergence_bps / 20)`; live liquidity строится только из реально доступных spreads. В historical OHLCV liquidity не выдумывается.

Минимальный warmup — 136 закрытых свечей. Все шкалы и thresholds — версионированные инженерные priors, не подобранные по финансовому результату.

## 7. Regime states

- `BULL_TREND`: trend ≥ 0.22 и breadth ≥ 0.10.
- `BEAR_TREND`: trend ≤ −0.22 и breadth ≤ −0.10.
- `SIDEWAYS`: |trend| ≤ 0.10 и |breadth| ≤ 0.22.
- `HIGH_VOLATILITY`: volatility score ≥ 0.65, имеет приоритет над направлением.
- `TRANSITION`: качественные данные есть, но критерии устойчивого состояния не выполнены.
- `UNCERTAIN`: не хватает символов/anchors или critical data quality < 0.75.

## 8. Regime distribution на 6h и 1d

На `2026-08-07`:

| Окно | Minutes | SIDEWAYS | TRANSITION | Прочие | Regime transitions |
|---|---:|---:|---:|---:|---:|
| 6h | 360 | 82 | 278 | 0 | 88 |
| 1d | 1,440 | 369 | 1,071 | 0 | 305 |

В эти окна directional trend был близок к нулю, поэтому доминирование `TRANSITION` не является торговым выводом.

## 9. Systemic Shock formula

Базовые веса: BTC/ETH downside 30%, breadth collapse 25%, correlation spike 15%, volatility spike 15%. Если доступны, добавляются liquidity deterioration 5% и multi-venue confirmation 10%; итог нормируется на сумму реально доступных весов. Anchor component берёт максимум нормированного падения BTC/ETH на 1/5/15/60m. Correlation усиливает shock только при отрицательном рынке.

Thresholds: CAUTION 0.30, DEFENSIVE 0.55, HALT 0.80. Emergency HALT дополнительно требует одновременно anchor ≥ 0.80, breadth ≥ 0.70 и correlation либо volatility ≥ 0.60 — одиночный небольшой индикатор HALT вызвать не может.

## 10. Shock states

- `NORMAL`: обычный shadow recommendation, multiplier 1.0.
- `CAUTION`: рекомендуется снизить новый риск, multiplier 0.75.
- `DEFENSIVE`: рекомендуется блокировать новые long, multiplier 0.
- `HALT`: рекомендуется не добавлять новый риск, multiplier 0; закрытие/снижение существующего риска разрешено.
- `UNKNOWN`: critical inputs ненадёжны; fail-closed recommendation, multiplier 0.

Это рекомендации будущему enforcement adapter; сейчас они не исполняются.

## 11. Transition / hysteresis rules

Обычное изменение подтверждается двумя последовательными шагами и проходит по одному уровню за раз. Перед recovery действует minimum dwell в два шага; восстановление также идёт последовательно, а не прыжком `HALT -> NORMAL`. Emergency HALT применяется сразу. Checkpoint сохраняет current/pending state, counts, last as-of и config fingerprint, поэтому resume точен.

## 12. BTC / ETH systemic contribution

BTC имеет 30% веса trend aggregate, ETH — 20%, остальная корзина — 50%. В shock берётся худший downside anchor из BTC/ETH. В 6h средний BTC 15m return был `+0.00455%`, ETH `−0.00268%`; в 1d соответственно `+0.01046%` и `+0.00739%`. Это слабые средние движения, а не устойчивый systemic decline.

## 13. Breadth findings

Средний breadth score: `−0.0642` на 6h и `+0.00917` на 1d. То есть в полном дне участие рынка в направлении почти сбалансировано; короткое 6h окно имело небольшой отрицательный уклон. Метрика равновзвешенная: крупная капитализация отдельного актива не маскирует поведение остальных 12 инструментов.

## 14. Correlation findings

Средний pairwise correlation score: `0.5431` на 6h и `0.4648` на 1d. Связность рынка была умеренной, но сама по себе не означала shock: в guard correlation считается стрессом только вместе с отрицательным trend/breadth. На полном universe доступно 66 пар.

## 15. Volatility findings

Средний robust volatility score: `0.04791` на 6h и `0.04754` на 1d, далеко ниже `HIGH_VOLATILITY=0.65`. Нормализация использует только прошлые окна median/MAD, поэтому единичный выброс не перестраивает baseline так сильно, как mean/std.

## 16. Cross-exchange contribution

На историческом 6h окне cross-exchange было доступно 359/360 минут, на 1d — 1,439/1,440; среднее agreement `0.9062` и `0.9023`. В live snapshot score `0.9347`; состояние `DEGRADED` означает неполное/неидеально синхронное venue observation, а не подмену Binance reference. Bybit остаётся только shadow input. За остальную часть 30d, где сохранённых Bybit candles нет, компонент честно `MISSING`, без backfill и без выдуманных значений.

## 17. Data-quality behavior

Каждый компонент маркируется `AVAILABLE`, `MISSING`, `STALE`, `DEGRADED` или `NOT_APPLICABLE`. Недостаточный warmup, malformed sequence, stale candles, отсутствие BTC/ETH или data quality < 0.75 переводят результат в `UNCERTAIN/UNKNOWN`. Исторический liquidity без spread/depth имеет `NOT_APPLICABLE`. Raw-trade inactivity остаётся warning и не ломает analytical readiness при свежих candles/features.

Финальный 75‑секундный live smoke дал `/ready=true` (`ready_with_warnings`), 12/12 available symbols, regime `SIDEWAYS`, shock `NORMAL`, data quality `1.0`. Binance: 646 accepted events (584 trades, 38 kline, 24 books); Bybit: 10,441 accepted events (642 trades, 171 kline, 9,628 books). Reconnects, continuity gaps, REST errors и duplicate trade IDs — 0. Warning `missing_trade_data:AVAX/USDT` был только freshness-сигналом raw trades.

## 18. Shadow financial equivalence

Сохранённый baseline не запускался повторно и не переписывался. Experiment `af5ff821-2ab2-562c-80a8-cb1842cd4530`, strategy `baseline-v1`, run result fingerprint `02e6a424…`, decision sequence fingerprint `4835b4b1…`; 115 trades, 38 wins, 77 losses, gross PnL `−26.5918957506 ₽`, fees `21.4706286658 ₽`, account net PnL `−48.0625244164 ₽`. Overlay не импортирует Decision/Risk/Paper и поэтому финансово нейтрален.

## 19. Retrospective 30d trade overlay

Это label существующих 115 entries по market state в момент входа; **нового trading replay не было**.

| Regime | Trades | Wins | Losses | Gross PnL, ₽ | Net PnL, ₽ | Gross expectancy, ₽/trade | Net expectancy after fees, ₽/trade |
|---|---:|---:|---:|---:|---:|---:|---:|
| BULL_TREND | 29 | 10 | 19 | −5.184500 | −10.130156 | −0.178776 | −0.349316 |
| HIGH_VOLATILITY | 10 | 3 | 7 | −1.862541 | −3.827643 | −0.186254 | −0.382764 |
| SIDEWAYS | 12 | 4 | 8 | −4.451269 | −6.592624 | −0.370939 | −0.549385 |
| TRANSITION | 64 | 21 | 43 | −15.093586 | −27.512101 | −0.235837 | −0.429877 |

| Shock | Trades | Wins | Losses | Gross PnL, ₽ | Net PnL, ₽ | Gross expectancy, ₽/trade | Net expectancy after fees, ₽/trade |
|---|---:|---:|---:|---:|---:|---:|---:|
| NORMAL | 107 | 36 | 71 | −22.831667 | −42.931993 | −0.213380 | −0.401234 |
| CAUTION | 8 | 2 | 6 | −3.760229 | −5.130531 | −0.470029 | −0.641316 |

BEAR/DEFENSIVE не имели entries; HALT не встречался. Сумма групп точно совпала по 115/38/77 и gross PnL/fees. Сумма position-level net отличается от account net на `1.38e−12 ₽` из-за уже существующей точности SQL NUMERIC attribution.

## 20. Statistical warning

**RETROSPECTIVE RESULTS ARE NOT OUT-OF-SAMPLE EVIDENCE.** Это описательная разметка тех же исторических сделок, а не доказательство на неизвестных данных, не causal counterfactual и не основание автоматически включать enforcement.

## 21. Resource usage

Использован один worker, CPU path, GPU disabled. 6h: 9.23 s, peak RSS 103.82 MiB, 3 SQL reads. 1d: 35.96 s, peak RSS 149.14 MiB, 8 SQL reads. 30d market-only overlay: 992.45 s, peak RSS 160.07 MiB, average CPU 8.13%, 182 SQL reads. Во всех окнах peak resident candles был ограничен 5,760 строками; guard не ставил выполнение на паузу.

## 22. Integrity / no-look-ahead

На шаге T допускаются только closed candles с `close_time <= T`; live service отдельно отбрасывает формирующуюся свечу. Тест с изменением future candle не меняет historical snapshot. Dataset/config/source/snapshot fingerprints версионированы; mutation выявляется. Full run и checkpoint/resume дают одинаковую последовательность. 30d overlay нашёл все 115 сохранённых entry timestamps, missing captures — 0.

## 23. Known limitations

- Пороги — инженерная гипотеза, а не обученная или статистически подтверждённая модель.
- Только 1m Spot и текущая корзина 12 symbols; нет multi-timeframe macro context.
- Pearson correlation на коротком окне нестабилен при почти постоянных returns.
- Historical spread/depth отсутствуют; cross-exchange history покрывает только один день.
- `TRANSITION` часто меняется: hysteresis есть у shock, но не у regime label.
- Compact audit append-only; автоматический cold archival/retention для Phase 7 наблюдений пока не реализован.
- Shadow overlay показывает ассоциацию, а не выгоду от блокировки сделок.

## 24. Security confirmation

Используются только публичные Spot market data. Нет private API keys, private endpoints, реальных ордеров, futures, leverage, shorts, LLM, agents, news или Telegram. API Phase 7 read-only. HALT не блокирует закрытие или уменьшение риска. Live smoke: Binance/Bybit `HEALTHY`, reconnects 0, gaps 0, REST errors 0, duplicate trade IDs 0; `/ready=true`.

## 25. Recommendation

Phase 7.0 соответствует Definition of Done и технически готова служить shadow foundation для исследования Phase 7.5. **Phase 7.5 сейчас не начинать и enforcement не включать.** Сначала зафиксировать более длинный forward shadow period, расширить независимое historical cross-exchange покрытие и определить pre-registered acceptance criteria без подгонки по этим 115 сделкам.
