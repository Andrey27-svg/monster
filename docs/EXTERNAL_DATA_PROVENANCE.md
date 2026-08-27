# External data provenance

Provenance (происхождение информации) отвечает на четыре вопроса: что было
получено, от кого, когда Monster это увидел и какие публикации могли быть копиями.
Он не доказывает истинность или влияние на цену.

## Неизменяемая цепочка

```text
SourceDefinition + fetch fingerprint
  -> ExternalDocument version + DocumentObservation
  -> ContentCluster + ClusterMembership + DocumentRelation
  -> ClaimCandidate + append-only ClaimOutcome
  -> ExternalEvent immutable revision + EventStatusObservation
  -> ExternalIntelligenceSnapshot(as_of, mode)
```

`ExternalDocument` (неизменяемая версия публикации) различает `published_at`,
`first_seen_at`, `observed_at` и `ingested_at`. Identity fingerprint стабилен при
редактировании URL/идентификатора, content hash создаёт новую версию при изменении
текста. Наблюдения `LIVE_OBSERVED` и `BACKFILLED` различаются; для одной версии
документа сохраняется не более одного наблюдения каждого режима.

## Повторы и копии

Exact deduplication (устранение точных повторов) использует identity + content
hash. Near-duplicate (почти одинаковая публикация) оценивается Jaccard-сходством
трёхсловных shingles и помещается в content cluster. Явные ссылки создают `CITES`;
возможны `DERIVED_FROM`, `LIKELY_COPY`, `UPDATE_OF`, `CORRECTION_OF`, `REPOST_OF`
и `UNKNOWN_RELATION`.

Группа независимости привязана к домену/источнику. Двадцать копий одной публикации
увеличат spread count, но не independent confirmation count. Официальный документ
получает `PRIMARY_CONFIRMED`; иначе выбирается наиболее ранний кандидат и статус
`PRIMARY_LIKELY`/`PRIMARY_UNKNOWN`.

## Утверждения, события и исправления

Claim (конкретное утверждение источника) сохраняет ссылку на документ, категорию,
сущности, символы, метод и качество extraction. Ненадёжный текст остаётся
`UNSTRUCTURED_CLAIM_CANDIDATE`. Исправления, опровержения и подтверждения добавляют
новые `ClaimOutcome` и `EventStatusObservation`; существующие записи не меняются.
Событие получает новую immutable revision в том же `event_family_id`, когда набор
доказательств расширяется.

Reliability (наблюдаемая надёжность источника) считается отдельно по категории.
Профиль публикует sample size (размер выборки), подтверждения, противоречия,
исправления и отдельную originality rate. Маленькая выборка остаётся видимой и не
маскируется единым «рейтингом доверия». Crowd sentiment не смешивается с factual
reliability и в Phase 8.0 не рассчитывается.

## Время и отсутствие утечки будущего

- `MONSTER_KNOWN_AT_TIME`: документ видим только если `observed_at <= as_of`;
- `HISTORICAL_RESEARCH`: документ может быть видим по `published_at <= as_of`, даже
  если Monster получил его позже. Это исследовательский режим, не честная
  симуляция доступной в тот момент информации.

Статусы и новые версии события также доступны только после времени наблюдения.
Изменение будущей публикации не меняет исторический snapshot. Fingerprint каждого
объекта и snapshot фиксирует версии и упорядоченный набор входов.

## Хранилище и аудит

Миграция `20260811_0017` создаёт 14 PostgreSQL-таблиц. Evidence/audit таблицы
append-only: триггеры отклоняют UPDATE/DELETE. Изменяемы только операционные cursor
и collector health. Payload JSON остаётся машинно читаемым; индексы покрывают
source, time, type, status и fingerprint. Полный внешний raw text никогда не
передаётся в финансовый контур.

