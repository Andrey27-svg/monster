from __future__ import annotations

import asyncio
import logging
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from typing import Callable

from monster.common.fingerprint import fingerprint
from monster.intelligence.collector import CollectionBatch, SourceCollector
from monster.intelligence.models import (
    AuditEventType,
    BackfillStatus,
    ClaimCategory,
    ClaimKind,
    ClaimOutcome,
    ClaimOutcomeStatus,
    ClusterMembership,
    CollectorHealth,
    ContentCluster,
    DocumentObservation,
    DocumentRelation,
    DocumentStatus,
    EventStatus,
    EventStatusObservation,
    ExternalAuditEvent,
    ExternalDocument,
    ExternalEvent,
    ExternalIntelligenceSnapshot,
    ExternalSourceCursor,
    HistoricalMode,
    IntelligenceStatus,
    OfficialStatus,
    PrimarySourceStatus,
    RelationType,
    SourceHealthState,
    SourceReliabilityProfile,
)
from monster.intelligence.processing import (
    affected_scope,
    build_document,
    extract_claim,
    near_duplicate_similarity,
)
from monster.intelligence.registry import SourceRegistry
from monster.intelligence.repository import IntelligenceRepository
from monster.runtime.models import IngestionMode


logger = logging.getLogger(__name__)
_NAMESPACE = uuid.UUID("c2470208-4df5-493a-9dbb-15e143877108")


def _id(kind: str, value: object) -> str:
    return str(uuid.uuid5(_NAMESPACE, f"{kind}:{fingerprint(value)}"))


class IntelligenceService:
    """Deterministic research sidecar. It has no trading dependency or output."""

    def __init__(
        self,
        repository: IntelligenceRepository,
        registry: SourceRegistry,
        *,
        near_duplicate_threshold: float = 0.82,
        dedup_candidate_limit: int = 1000,
        max_raw_chars: int = 200_000,
        max_normalized_chars: int = 100_000,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        if not 0.5 <= near_duplicate_threshold <= 1:
            raise ValueError("near duplicate threshold must be in [0.5, 1]")
        self.repository = repository
        self.registry = registry
        self.near_duplicate_threshold = near_duplicate_threshold
        self.dedup_candidate_limit = dedup_candidate_limit
        self.max_raw_chars = max_raw_chars
        self.max_normalized_chars = max_normalized_chars
        self._now = now or (lambda: datetime.now(UTC))
        self.duplicates = 0
        self.request_count = 0
        self.retries = 0
        self.rate_limit_events = 0
        self.source_failures = 0

    async def initialize(self) -> None:
        for source in self.registry.list():
            created = await self.repository.register_source(source)
            if created:
                await self._audit(
                    AuditEventType.SOURCE_REGISTERED,
                    occurred_at=source.created_at,
                    source_id=source.source_id,
                    object_id=source.source_id,
                    detail={"config_fingerprint": source.config_fingerprint},
                )
            if not source.enabled:
                await self.repository.upsert_health(CollectorHealth(
                    source_id=source.source_id,
                    state=SourceHealthState.DISABLED,
                    checked_at=self._now(),
                ))

    async def _audit(
        self,
        event_type: AuditEventType,
        *,
        occurred_at: datetime,
        source_id: str | None,
        object_id: str | None,
        detail: dict[str, object],
    ) -> None:
        semantic = {
            "event_type": event_type,
            "source_id": source_id,
            "object_id": object_id,
            "occurred_at": occurred_at,
            "detail": detail,
        }
        value_fingerprint = fingerprint(semantic)
        await self.repository.append_audit(ExternalAuditEvent(
            audit_id=_id("audit", semantic),
            event_type=event_type,
            source_id=source_id,
            object_id=object_id,
            occurred_at=occurred_at,
            detail=detail,
            fingerprint=value_fingerprint,
        ))

    async def ingest_batch(
        self,
        batch: CollectionBatch,
        *,
        ingestion_mode: IngestionMode,
        ingested_at: datetime | None = None,
    ) -> dict[str, int]:
        source = self.registry.get(batch.source_id)
        ingested = ingested_at or self._now()
        self.request_count += batch.request_count
        self.retries += batch.retries
        self.rate_limit_events += batch.rate_limit_events
        counts = {"documents": 0, "duplicates": 0, "clusters": 0, "claims": 0, "events": 0}
        ordered = sorted(
            batch.items,
            key=lambda item: (item.published_at or batch.observed_at, item.source_document_id or item.canonical_url),
        )
        updated_pairs: list[tuple[ExternalDocument, ExternalDocument]] = []
        for item in ordered:
            # Build once to obtain stable identity/content fingerprints.
            provisional = build_document(
                item,
                source,
                observed_at=batch.observed_at,
                ingested_at=ingested,
                ingestion_mode=ingestion_mode,
                fetch_fingerprint=batch.fetch_fingerprint,
                max_raw_chars=self.max_raw_chars,
                max_normalized_chars=self.max_normalized_chars,
            )
            latest = await self.repository.latest_document_for_identity(provisional.identity_fingerprint)
            existing = await self.repository.find_document_version(
                provisional.identity_fingerprint, provisional.content_hash
            )
            first_seen = latest.first_seen_at if latest is not None else batch.observed_at
            document = provisional.model_copy(update={"first_seen_at": first_seen})
            if existing is not None:
                document = existing
                self.duplicates += 1
                counts["duplicates"] += 1
            else:
                if latest is not None:
                    document = document.model_copy(update={"status": DocumentStatus.UPDATED})
                if await self.repository.save_document(document):
                    counts["documents"] += 1
                    await self._audit(
                        AuditEventType.DOCUMENT_UPDATED if latest else AuditEventType.DOCUMENT_FIRST_SEEN,
                        occurred_at=ingested,
                        source_id=source.source_id,
                        object_id=document.document_id,
                        detail={"content_hash": document.content_hash, "mode": ingestion_mode.value},
                    )
                if latest is not None:
                    updated_pairs.append((document, latest))
            observation_payload = {
                "document_id": document.document_id,
                "mode": ingestion_mode,
            }
            observation_id = _id("observation-v2", observation_payload)
            if await self.repository.get_observation(observation_id) is None:
                await self.repository.append_observation(DocumentObservation(
                    observation_id=observation_id,
                    document_id=document.document_id,
                    source_id=source.source_id,
                    observed_at=batch.observed_at,
                    ingested_at=ingested,
                    ingestion_mode=ingestion_mode,
                    content_hash=document.content_hash,
                    fetch_fingerprint=batch.fetch_fingerprint,
                    status=document.status,
                ))
            if existing is None:
                cluster_created = await self._cluster(document, source, ingested)
                counts["clusters"] += int(cluster_created)
                claim = extract_claim(document, created_at=ingested)
                if document.status is not DocumentStatus.QUARANTINED_FUTURE_TIME:
                    counts["claims"] += int(await self.repository.save_claim(claim))
                    await self._audit(
                        AuditEventType.CLAIM_EXTRACTED,
                        occurred_at=ingested,
                        source_id=source.source_id,
                        object_id=claim.claim_id,
                        detail={"category": claim.claim_category.value, "method": claim.extraction_method.value},
                    )
        for document, previous in updated_pairs:
            await self._relation(
                document, previous, RelationType.UPDATE_OF, 1.0,
                "same source identity with new immutable content", ingested,
            )
        counts["events"] = await self._materialize_events(ingested)
        claims_by_document = {
            claim.document_id: claim for claim in await self.repository.list_claims()
        }
        for document, previous in updated_pairs:
            new_claim = claims_by_document.get(document.document_id)
            old_claim = claims_by_document.get(previous.document_id)
            if new_claim and old_claim and new_claim.claim_category is ClaimCategory.CORRECTION:
                await self.record_claim_outcome(
                    old_claim.claim_id,
                    status=(
                        ClaimOutcomeStatus.RETRACTED
                        if "retract" in document.normalized_text.casefold()
                        else ClaimOutcomeStatus.CORRECTED
                    ),
                    evidence_document_ids=(document.document_id,),
                    resolved_at=ingested,
                    reason="same source identity published an explicit correction/retraction",
                )
        if counts["documents"]:
            await self._refresh_reliability(ingested)
        cursor = ExternalSourceCursor(
            source_id=source.source_id,
            last_seen_document=(ordered[-1].source_document_id or ordered[-1].canonical_url) if ordered else None,
            last_successful_poll=batch.observed_at,
            last_live_observation=(batch.observed_at if ingestion_mode is IngestionMode.LIVE_OBSERVED else None),
            backfill_cursor=(ordered[0].source_document_id or ordered[0].canonical_url) if ordered else None,
            coverage_start=min((item.published_at for item in ordered if item.published_at), default=None),
            coverage_end=max((item.published_at for item in ordered if item.published_at), default=None),
            backfill_status=batch.backfill_status,
            health=SourceHealthState.HEALTHY,
        )
        old_cursor = await self.repository.get_cursor(source.source_id)
        if old_cursor is not None:
            cursor = cursor.model_copy(update={
                "coverage_start": min(filter(None, (old_cursor.coverage_start, cursor.coverage_start)), default=None),
                "last_live_observation": cursor.last_live_observation or old_cursor.last_live_observation,
            })
        await self.repository.upsert_cursor(cursor)
        await self.repository.upsert_health(CollectorHealth(
            source_id=source.source_id,
            state=SourceHealthState.HEALTHY,
            checked_at=batch.observed_at,
            last_successful_poll=batch.observed_at,
            requests=batch.request_count,
            retries=batch.retries,
            rate_limit_events=batch.rate_limit_events,
        ))
        if ingestion_mode is IngestionMode.BACKFILLED:
            await self._audit(
                AuditEventType.BACKFILL_COMPLETED,
                occurred_at=ingested,
                source_id=source.source_id,
                object_id=source.source_id,
                detail={"status": batch.backfill_status.value, "documents": counts["documents"]},
            )
        return counts

    async def record_failure(self, source_id: str, exc: Exception, *, checked_at: datetime) -> None:
        self.source_failures += 1
        previous = next((item for item in await self.repository.list_health() if item.source_id == source_id), None)
        state = SourceHealthState.RATE_LIMITED if "429" in str(exc) else SourceHealthState.DEGRADED
        health = CollectorHealth(
            source_id=source_id,
            state=state,
            checked_at=checked_at,
            last_successful_poll=previous.last_successful_poll if previous else None,
            consecutive_failures=(previous.consecutive_failures + 1 if previous else 1),
            requests=(previous.requests if previous else 0),
            retries=(previous.retries if previous else 0),
            rate_limit_events=(previous.rate_limit_events + int(state is SourceHealthState.RATE_LIMITED) if previous else int(state is SourceHealthState.RATE_LIMITED)),
            detail=type(exc).__name__,
        )
        await self.repository.upsert_health(health)
        await self._audit(
            AuditEventType.SOURCE_HEALTH_DEGRADED,
            occurred_at=checked_at,
            source_id=source_id,
            object_id=source_id,
            detail={"error_type": type(exc).__name__},
        )

    async def _cluster(self, document: ExternalDocument, source, created_at: datetime) -> bool:
        documents = (await self.repository.list_documents())[-self.dedup_candidate_limit:]
        documents = [candidate for candidate in documents if candidate.document_id != document.document_id]
        best: ExternalDocument | None = None
        similarity = 0.0
        for candidate in documents:
            score = 1.0 if candidate.content_hash == document.content_hash else near_duplicate_similarity(
                candidate.normalized_text, document.normalized_text
            )
            if score > similarity or (score == similarity and best and candidate.document_id < best.document_id):
                best, similarity = candidate, score
        existing_members = await self.repository.list_cluster_members()
        member_by_doc = {item.document_id: item for item in existing_members}
        created = False
        if best is not None and similarity >= self.near_duplicate_threshold:
            anchor_member = member_by_doc.get(best.document_id)
            cluster_id = anchor_member.cluster_id if anchor_member else _id("cluster", best.document_id)
            relation_hint = RelationType.REPOST_OF if similarity == 1 else RelationType.LIKELY_COPY
            independence_group = anchor_member.independence_group if anchor_member else best.document_id
            await self._relation(document, best, relation_hint, similarity, "bounded shingle similarity", created_at)
        else:
            cluster_id = _id("cluster", document.document_id)
            relation_hint = RelationType.UNKNOWN_RELATION
            independence_group = document.source_id
        primary_status = (
            PrimarySourceStatus.PRIMARY_CONFIRMED
            if source.official_status is OfficialStatus.OFFICIAL
            else PrimarySourceStatus.PRIMARY_LIKELY
        )
        cluster_payload = {
            "cluster_id": cluster_id,
            "method": "token-shingle-jaccard",
            "version": "near-dedup-v1",
        }
        cluster = ContentCluster(
            cluster_id=cluster_id,
            created_at=created_at,
            similarity_method="token-shingle-jaccard",
            similarity_version="near-dedup-v1",
            primary_document_id=(document.document_id if similarity < self.near_duplicate_threshold else best.document_id if best else None),
            primary_status=primary_status if similarity < self.near_duplicate_threshold else PrimarySourceStatus.PRIMARY_LIKELY,
            fingerprint=fingerprint(cluster_payload),
        )
        if not any(item.cluster_id == cluster_id for item in await self.repository.list_clusters()):
            created = await self.repository.save_cluster(cluster)
            if created:
                await self._audit(
                    AuditEventType.CLUSTER_CREATED,
                    occurred_at=created_at,
                    source_id=document.source_id,
                    object_id=cluster_id,
                    detail={"method": cluster.similarity_method},
                )
        await self.repository.add_cluster_member(ClusterMembership(
            cluster_id=cluster_id,
            document_id=document.document_id,
            similarity=similarity if best else 1.0,
            independence_group=independence_group,
            relation_hint=relation_hint,
            created_at=created_at,
        ))
        # Explicit citations override similarity inference but never invent a target.
        by_url = {candidate.canonical_url: candidate for candidate in documents}
        for cited_url in document.cited_urls:
            target = by_url.get(cited_url)
            if target is not None and target.document_id != document.document_id:
                await self._relation(document, target, RelationType.CITES, 1.0, "explicit feed link", created_at)
        return created

    async def _relation(self, left, right, kind, confidence, evidence, created_at) -> None:
        payload = {"from": left.document_id, "to": right.document_id, "type": kind}
        await self.repository.append_relation(DocumentRelation(
            relation_id=_id("relation", payload),
            from_document_id=left.document_id,
            to_document_id=right.document_id,
            relation_type=kind,
            confidence=confidence,
            evidence=evidence,
            created_at=created_at,
            fingerprint=fingerprint(payload),
        ))

    async def _materialize_events(self, created_at: datetime) -> int:
        documents = {item.document_id: item for item in await self.repository.list_documents()}
        claims = await self.repository.list_claims()
        members = {item.document_id: item for item in await self.repository.list_cluster_members()}
        sources = {item.source_id: item for item in await self.repository.list_sources()}
        grouped: dict[str, list] = defaultdict(list)
        for claim in claims:
            document = documents[claim.document_id]
            date_key = (claim.event_time or document.published_at or document.first_seen_at).date().isoformat()
            semantic = {
                "category": claim.claim_category,
                "symbols": claim.affected_symbols,
                "entities": claim.subject_entities,
                "predicate": claim.predicate,
                "date": date_key,
            }
            if claim.claim_category is ClaimCategory.UNKNOWN or not (
                claim.affected_symbols or claim.subject_entities
            ):
                semantic["conservative_cluster"] = members.get(
                    claim.document_id
                ).cluster_id if claim.document_id in members else claim.document_id
            grouped[fingerprint(semantic)].append(claim)
        created = 0
        for semantic_key, group in grouped.items():
            group_docs = [documents[claim.document_id] for claim in group]
            group_members = [members[document.document_id] for document in group_docs if document.document_id in members]
            clusters = sorted({item.cluster_id for item in group_members})
            independence = {item.independence_group for item in group_members}
            official = [doc for doc in group_docs if sources[doc.source_id].official_status is OfficialStatus.OFFICIAL]
            primary = min(official or group_docs, key=lambda doc: (doc.published_at or doc.first_seen_at, doc.document_id))
            primary_status = PrimarySourceStatus.PRIMARY_CONFIRMED if official else (
                PrimarySourceStatus.PRIMARY_LIKELY if group_docs else PrimarySourceStatus.PRIMARY_UNKNOWN
            )
            status = EventStatus.CONFIRMED if official else (
                EventStatus.PARTIALLY_CONFIRMED if len(independence) >= 2 else EventStatus.UNCONFIRMED
            )
            if all(claim.claim_kind is ClaimKind.UNSTRUCTURED_CLAIM_CANDIDATE for claim in group):
                status = EventStatus.UNKNOWN
            event_family_id = str(uuid.uuid5(_NAMESPACE, f"event-family:{semantic_key}"))
            first_published = min(filter(None, (doc.published_at for doc in group_docs)), default=None)
            first_seen = min(doc.first_seen_at for doc in group_docs)
            representative = group[0]
            payload = {
                "event_key": semantic_key,
                "claims": sorted(claim.claim_id for claim in group),
                "primary": primary.document_id,
                "independence": sorted(independence),
                "version": "event-v1",
            }
            event_id = str(uuid.uuid5(_NAMESPACE, f"event-version:{fingerprint(payload)}"))
            if await self.repository.get_event(event_id) is not None:
                continue
            event = ExternalEvent(
                event_id=event_id,
                event_family_id=event_family_id,
                event_type=representative.claim_category,
                event_time=min(filter(None, (claim.event_time for claim in group)), default=None),
                first_known_publication_time=first_published,
                first_seen_by_monster=first_seen,
                affected_entities=tuple(sorted({value for claim in group for value in claim.subject_entities})),
                affected_symbols=tuple(sorted({value for claim in group for value in claim.affected_symbols})),
                affected_scope=affected_scope(representative),
                source_cluster_id=clusters[0] if clusters else "UNCLUSTERED",
                primary_source_document_id=primary.document_id,
                primary_source_status=primary_status,
                independent_confirmation_count=len(independence),
                spread_count=len(group_docs),
                initial_status=status,
                reliability_dimensions={"category_specific": True, "sample_size_exposed": True},
                importance_dimensions={
                    "official_source": bool(official),
                    "independent_confirmations": len(independence),
                    "affected_symbol_count": len({value for claim in group for value in claim.affected_symbols}),
                    "direction": "UNKNOWN",
                },
                claim_ids=tuple(sorted(claim.claim_id for claim in group)),
                fingerprint=fingerprint(payload),
                created_at=created_at,
            )
            if await self.repository.save_event(event):
                created += 1
                await self._audit(
                    AuditEventType.EVENT_CREATED,
                    occurred_at=created_at,
                    source_id=primary.source_id,
                    object_id=event.event_id,
                    detail={"type": event.event_type.value, "status": status.value},
                )
        return created

    async def record_claim_outcome(
        self,
        claim_id: str,
        *,
        status: ClaimOutcomeStatus,
        evidence_document_ids: tuple[str, ...],
        resolved_at: datetime,
        reason: str,
    ) -> ClaimOutcome:
        claims = {item.claim_id: item for item in await self.repository.list_claims()}
        if claim_id not in claims:
            raise KeyError("claim not found")
        payload = {
            "claim_id": claim_id,
            "status": status,
            "evidence": sorted(evidence_document_ids),
            "resolved_at": resolved_at,
            "reason": reason,
        }
        outcome = ClaimOutcome(
            outcome_id=_id("claim-outcome", payload),
            claim_id=claim_id,
            status=status,
            evidence_document_ids=evidence_document_ids,
            resolved_at=resolved_at,
            reason=reason,
            fingerprint=fingerprint(payload),
        )
        if await self.repository.append_claim_outcome(outcome):
            await self._audit(
                AuditEventType.CLAIM_RESOLVED,
                occurred_at=resolved_at,
                source_id=claims[claim_id].source_id,
                object_id=claim_id,
                detail={"status": status.value},
            )
        event_status = {
            ClaimOutcomeStatus.CONFIRMED: EventStatus.CONFIRMED,
            ClaimOutcomeStatus.CONTRADICTED: EventStatus.CONTRADICTED,
            ClaimOutcomeStatus.CORRECTED: EventStatus.CORRECTED,
            ClaimOutcomeStatus.RETRACTED: EventStatus.RETRACTED,
            ClaimOutcomeStatus.UNRESOLVED: EventStatus.UNCONFIRMED,
        }[status]
        for event in await self.repository.list_events():
            if claim_id not in event.claim_ids:
                continue
            status_payload = {
                "event_id": event.event_id,
                "status": event_status,
                "claim_id": claim_id,
                "outcome": outcome.outcome_id,
                "observed_at": resolved_at,
            }
            observation = EventStatusObservation(
                status_observation_id=_id("event-status", status_payload),
                event_id=event.event_id,
                status=event_status,
                evidence_claim_ids=(claim_id,),
                observed_at=resolved_at,
                reason=reason,
                fingerprint=fingerprint(status_payload),
            )
            if await self.repository.append_event_status(observation):
                await self._audit(
                    AuditEventType.EVENT_CORRECTED,
                    occurred_at=resolved_at,
                    source_id=claims[claim_id].source_id,
                    object_id=event.event_id,
                    detail={"status": event_status.value},
                )
        return outcome

    async def _refresh_reliability(self, calculated_at: datetime) -> None:
        claims = await self.repository.list_claims()
        outcomes = await self.repository.list_claim_outcomes()
        relations = await self.repository.list_relations()
        outcome_by_claim = defaultdict(list)
        for outcome in outcomes:
            outcome_by_claim[outcome.claim_id].append(outcome)
        copied_docs = {item.from_document_id for item in relations if item.relation_type in {RelationType.LIKELY_COPY, RelationType.REPOST_OF, RelationType.DERIVED_FROM}}
        grouped: dict[tuple[str, ClaimCategory], list] = defaultdict(list)
        for claim in claims:
            grouped[(claim.source_id, claim.claim_category)].append(claim)
        for (source_id, category), values in grouped.items():
            confirmed = sum(any(item.status.value == "CONFIRMED" for item in outcome_by_claim[claim.claim_id]) for claim in values)
            contradicted = sum(any(item.status.value == "CONTRADICTED" for item in outcome_by_claim[claim.claim_id]) for claim in values)
            corrected = sum(any(item.status.value == "CORRECTED" for item in outcome_by_claim[claim.claim_id]) for claim in values)
            copied = sum(claim.document_id in copied_docs for claim in values)
            original = len(values) - copied
            metrics = {
                "source_id": source_id,
                "category": category,
                "observed": len(values),
                "confirmed": confirmed,
                "contradicted": contradicted,
                "corrected": corrected,
                "original": original,
                "copied": copied,
                "version": "reliability-v1",
            }
            profile_fingerprint = fingerprint(metrics)
            await self.repository.save_reliability_profile(SourceReliabilityProfile(
                profile_id=_id("reliability", metrics),
                source_id=source_id,
                claim_category=category,
                observed_claims=len(values),
                confirmed_claims=confirmed,
                contradicted_claims=contradicted,
                corrected_claims=corrected,
                original_claims=original,
                copied_claims=copied,
                sample_size=len(values),
                correction_rate=(corrected / len(values) if values else None),
                originality_rate=(original / len(values) if values else None),
                fingerprint=profile_fingerprint,
                calculated_at=calculated_at,
            ))

    async def snapshot(self, *, as_of: datetime, mode: HistoricalMode) -> ExternalIntelligenceSnapshot:
        documents = await self.repository.list_documents()
        if mode is HistoricalMode.MONSTER_KNOWN_AT_TIME:
            visible_docs = [item for item in documents if item.observed_at <= as_of]
        else:
            visible_docs = [item for item in documents if item.published_at is not None and item.published_at <= as_of]
        ids = {item.document_id for item in visible_docs}
        claims = [item for item in await self.repository.list_claims() if item.document_id in ids]
        claim_ids = {item.claim_id for item in claims}
        candidates = [
            item for item in await self.repository.list_events()
            if item.claim_ids and set(item.claim_ids).issubset(claim_ids)
            and (mode is HistoricalMode.HISTORICAL_RESEARCH or item.created_at <= as_of)
        ]
        latest_by_family: dict[str, ExternalEvent] = {}
        for item in candidates:
            current = latest_by_family.get(item.event_family_id)
            if current is None or (len(item.claim_ids), item.created_at, item.event_id) > (
                len(current.claim_ids), current.created_at, current.event_id
            ):
                latest_by_family[item.event_family_id] = item
        events = sorted(
            latest_by_family.values(),
            key=lambda item: (item.first_seen_by_monster, item.event_id),
        )
        statuses: dict[str, EventStatus] = {item.event_id: item.initial_status for item in events}
        for item in await self.repository.list_event_statuses():
            if item.event_id in statuses and item.observed_at <= as_of:
                statuses[item.event_id] = item.status
        health = tuple(await self.repository.list_health())
        payload = {
            "as_of": as_of,
            "mode": mode,
            "documents": [item.document_id for item in visible_docs],
            "claims": [item.claim_id for item in claims],
            "events": [item.event_id for item in events],
            "statuses": statuses,
            "version": "external-snapshot-v1",
        }
        return ExternalIntelligenceSnapshot(
            as_of=as_of,
            mode=mode,
            documents=tuple(visible_docs),
            claims=tuple(claims),
            events=tuple(events),
            event_statuses=statuses,
            source_health=health,
            fingerprint=fingerprint(payload),
        )

    async def status(self) -> IntelligenceStatus:
        sources = [item for item in await self.repository.list_sources() if item.enabled]
        health = await self.repository.list_health()
        cursors = [await self.repository.get_cursor(source.source_id) for source in sources]
        healthy = sum(item.state is SourceHealthState.HEALTHY for item in health)
        degraded = len(sources) - healthy
        partial = sum(item is not None and item.backfill_status is BackfillStatus.PARTIAL for item in cursors)
        complete = sum(item is not None and item.backfill_status is BackfillStatus.COMPLETE for item in cursors)
        documents = await self.repository.list_documents()
        claims = await self.repository.list_claims()
        events = await self.repository.list_events()
        state = SourceHealthState.HEALTHY if sources and healthy == len(sources) else SourceHealthState.DEGRADED
        return IntelligenceStatus(
            state=state,
            current=bool(sources) and healthy == len(sources),
            enabled_sources=len(sources),
            healthy_sources=healthy,
            degraded_sources=degraded,
            backfill_complete=complete,
            backfill_partial=partial,
            documents=len(documents),
            claims=len(claims),
            events=len(events),
            duplicates=self.duplicates,
            requests=self.request_count,
            retries=self.retries,
            rate_limit_events=self.rate_limit_events,
            warnings=tuple(
                f"source_{item.state.value.lower()}:{item.source_id}"
                for item in health if item.state is not SourceHealthState.HEALTHY
            ),
        )


class CollectorCoordinator:
    """Sequential, bounded polling. A source failure cannot stop other sources."""

    def __init__(
        self,
        service: IntelligenceService,
        collectors: tuple[SourceCollector, ...],
        *,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.service = service
        self.collectors = collectors
        self._now = now or (lambda: datetime.now(UTC))
        self._stop = asyncio.Event()

    async def startup_backfill(self) -> dict[str, str]:
        results: dict[str, str] = {}
        for collector in self.collectors:
            observed_at = self._now()
            try:
                cursor = await self.service.repository.get_cursor(collector.source.source_id)
                batch = await collector.backfill(
                    observed_at=observed_at,
                    cursor=cursor.backfill_cursor if cursor else None,
                )
                await self.service.ingest_batch(
                    batch, ingestion_mode=IngestionMode.BACKFILLED, ingested_at=self._now()
                )
                results[collector.source.source_id] = batch.backfill_status.value
            except Exception as exc:
                logger.warning("External source backfill failed", extra={"source_id": collector.source.source_id, "error_type": type(exc).__name__})
                await self.service.record_failure(collector.source.source_id, exc, checked_at=observed_at)
                results[collector.source.source_id] = BackfillStatus.FAILED.value
        return results

    async def poll_once(self) -> dict[str, str]:
        results: dict[str, str] = {}
        for collector in self.collectors:
            observed_at = self._now()
            try:
                batch = await collector.poll_latest(observed_at=observed_at)
                await self.service.ingest_batch(
                    batch, ingestion_mode=IngestionMode.LIVE_OBSERVED, ingested_at=self._now()
                )
                results[collector.source.source_id] = "HEALTHY"
            except Exception as exc:
                logger.warning("External source poll failed", extra={"source_id": collector.source.source_id, "error_type": type(exc).__name__})
                await self.service.record_failure(collector.source.source_id, exc, checked_at=observed_at)
                results[collector.source.source_id] = "DEGRADED"
        return results

    async def run(self) -> None:
        await self.startup_backfill()
        while not self._stop.is_set():
            interval = min((item.source.polling_interval_seconds for item in self.collectors), default=300)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=interval)
            except TimeoutError:
                await self.poll_once()

    def stop(self) -> None:
        self._stop.set()

    async def close(self) -> None:
        self.stop()
        for collector in self.collectors:
            await collector.close()
