# Source intelligence

Phase 8.0 добавляет параллельный read-only контур внешней информации. Он собирает
публичные структурированные ленты, сохраняет происхождение данных и строит
детерминированный временной срез. Он не входит в Scanner, Decision, Risk или Paper.

## Реестр и источники

`SourceRegistry` (реестр источников) хранит тип, домен, метод получения, приоритет,
официальный статус, интервал опроса и возможности истории. Модель поддерживает
`OFFICIAL`, `MEDIA`, `SOCIAL`, `FORUM_COMMUNITY`, `MESSAGING`, `BLOG_ANALYST` и
`AGGREGATOR`. В живом MVP включены только три небольшие публичные ленты:

- Ethereum Foundation Blog RSS — официальный источник;
- Bitcoin Core GitHub releases Atom — официальный источник;
- CoinDesk RSS — независимое медиа.

Social, messaging, forums, analyst blogs и aggregators представлены типами, но не
подключены без проверенного публичного структурированного контракта.

## Сбор

`SourceCollector` (контролируемый адаптер получения данных) отделён от обработки и
хранилища. Реализация RSS/Atom:

- работает только по HTTPS и только с точными allowlisted-доменами;
- проверяет DNS/IP перед каждым запросом и перенаправлением;
- допускает не более двух повторно проверенных redirect;
- ограничивает размер ответа, число элементов, timeout и число повторов;
- уважает `Retry-After`, применяет bounded backoff с jitter;
- проверяет MIME, отклоняет DTD/entities и некорректный XML;
- обрабатывает источники последовательно: отказ одного не блокирует остальные.

`ExternalSourceCursor` (курсор прогресса источника) хранит последний документ,
успешный опрос, live-наблюдение, покрытие и статус backfill. Backfill — ограниченная
загрузка доступной прошлой истории. Лента не объявляется полной: для всех трёх
источников текущий честный статус `PARTIAL`.

## Нормализация и чтение

HTML/script/style удаляются, Unicode нормализуется, tracking-параметры URL
отбрасываются. Внешний текст всегда считается недоверенными данными. API не
возвращает полный raw body, только ограниченный excerpt и явный trust marker.

Read-only маршруты:

- `GET /intelligence/sources` и `/intelligence/sources/{source_id}`;
- `GET /intelligence/documents`;
- `GET /intelligence/claims`;
- `GET /intelligence/events` и `/intelligence/events/{event_id}`;
- `GET /intelligence/status`;
- `GET /intelligence/timeline`.

Фильтры поддерживают symbol, event type, source, status, time range и ingestion
mode там, где поле применимо. Timeline возвращает документы, утверждения, события,
времена публикации/первого наблюдения и связи; `causal_conclusion` всегда `null`.

## Готовность и ресурсы

External intelligence имеет отдельный health. В `/ready` он публикуется с
`affects_market_readiness=false`: недоступный блог не блокирует основной рыночный
контур. По умолчанию один worker, hard maximum два, GPU запрещён конфигурацией.
Хранилище и ответ ограничены, опросы rate-safe. Для локального запуска сервер не
нужен: достаточно приложения и PostgreSQL.

## Границы

Нет LLM, sentiment-модели, причинных выводов, buy/sell, изменения baseline-v1,
Scanner, Decision, Risk, Paper, приватных API, ключей или реальных ордеров.

