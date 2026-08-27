# Phase 8.0 report — external information pipeline

## Результат

Реализован локальный детерминированный sidecar публичной информации: реестр,
bounded RSS/Atom collector, cursor/backfill, immutable документы и наблюдения,
exact/near dedup, copy clusters, provenance relations, claims, versioned events,
category-specific reliability, snapshots и read-only API. Контур независим от
рыночной/финансовой готовности и не меняет торговое поведение.

## Реальный ограниченный pilot

Проверка 11 августа 2026 года использовала три публичные ленты, не более 25
элементов на запрос: 61 документ, 61 cluster, 61 claim и 61 event family. После
backfill выполнены немедленный restart и live poll. Все три источника завершили
poll как `HEALTHY`, backfill честно остался `PARTIAL`; cursor заполнен и
`first_seen_at` сохранился. Повторные выдачи были распознаны, логические документы
не размножились. Ошибок источника, retries и rate-limit событий — 0.

Runtime: 8.756 s, CPU 2.406 s, peak RSS 103,964,672 bytes (около 99.15 MiB).
Отношения Phase 8.0 заняли 2,162,688 bytes (около 2.06 MiB) в рабочей PostgreSQL,
включая индексы. В этой БД есть дополнительные observations ранних pilot-прогонов;
текущий код ограничивает их двумя на версию документа (по одному на режим).
Оценка устойчивого прироста при текущих лентах: около 1.1 MiB/день или 33 MiB/месяц;
это инженерная оценка, а не гарантия. Относительно проверенного backup размером
914,697,715 bytes текущие отношения составляют около 0.236%; сжатый прирост backup
ожидается меньше, но отдельный полный backup ради Phase 8.0 не создавался.

Full-app smoke подтвердил external intelligence `HEALTHY`, 3/3 sources. Старый
финансовый runtime остался `RECOVERY_REQUIRED` из-за сохранённой ревизии 0016 при
текущей 0017; fail-closed барьер намеренно не обходился. В `/ready` внешний блок
имеет `affects_market_readiness=false`, а его degraded-состояние не добавляет
market readiness reason — это отдельно покрыто тестом.

## Проверки

Покрыты exact/near dedup, копии и независимость, primary source, append-only
corrections, reliability/sample size, все 12 entity mappings, ambiguous entity,
affected scopes, оба historical mode, future update/no-look-ahead, timeline/API,
restart/cursor/source isolation, SQL roundtrip, SSRF/private DNS/redirect, HTTP и
credentials rejection, MIME, DTD/entities, oversized response/text, malformed XML,
bounded retry/rate и неизменность baseline decision output.

Финальный контрольный прогон: `419/419` pytest-тестов прошли, из них 69 добавлены
для Phase 8.0; `compileall` завершился без ошибок; `alembic current` показывает
`20260811_0017 (head)`, а `alembic check` — `No new upgrade operations detected`.
Новый 30-дневный replay не выполнялся.

## Ограничения

- RSS даёт ограниченное окно, поэтому историческое покрытие неполное.
- GitHub Atom не всегда даёт пригодное отдельное publication time; поле остаётся
  `null`, а не угадывается.
- Правила claim extraction консервативны и англоязычны; сложный смысл остаётся
  unstructured.
- Near-duplicate — foundation, а не универсальное семантическое сравнение.
- Reliability описательная и при малой выборке не означает статистическую
  достоверность.
- Event before price move не означает event caused price move.

## Явно не реализовано

LLM, агенты, sentiment, causal explanation, Trade Autopsy, Phase 8.5, server/GPU,
private exchange API, keys, real orders, изменение Scanner/Decision/Risk/Paper или
baseline-v1.
