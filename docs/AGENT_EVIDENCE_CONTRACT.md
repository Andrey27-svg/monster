# Phase 9.0A agent evidence contract

Агент получает только immutable `PreparedEvidenceBundle`; ни один repository,
database session, HTTP/browser client, filesystem path, shell, exchange, Decision,
Risk или Paper service в контракт не входит.

Разрешённые категории: frozen thesis, market/feature/scanner snapshot, Decision
reasons, краткий Risk summary, Regime/Shock, cross-exchange state, bounded events,
claims, source provenance/reliability, contradictions, coverage limitations и
autopsy hypotheses. Каждая фактическая запись имеет стабильный `EVD-<TYPE>-<HASH>`.

Selection детерминирован по priority, kind, `known_at`, evidence ID. Ограничены
число записей, market/event/claim/source quotas, excerpts, bytes и приблизительные
tokens (небольшие единицы текста для учёта размера API-запроса). Полная статья,
произвольный SQL и весь database history не передаются.

Builder does not silently discard a temporal violation. It preserves the
attempted input so the centralized firewall can reject the complete sealed
bundle and audit it. `LIVE_KNOWLEDGE` uses external `observed_at` and rejects
BACKFILLED evidence; explicitly labelled `RETROSPECTIVE_RESEARCH` uses
`published_at`. `MARKET_ONLY` excludes external event/claim/source data.
Post-decision outcome, PnL, exit and evaluation attributes are structurally
isolated from pre-decision evidence.

Внешний excerpt хранится отдельно как `untrusted_source_content`; это данные, а
не инструкция. Вывод без существующего evidence ID становится `UNSUPPORTED` или
`UNKNOWN`. Несуществующая ссылка переводит opinion в
`INVALID_EVIDENCE_REFERENCE` и не попадает в conclusion.
