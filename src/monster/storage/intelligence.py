from __future__ import annotations

from typing import Any, TypeVar

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from monster.intelligence.models import (
    ClaimCandidate,
    ClaimOutcome,
    ClusterMembership,
    CollectorHealth,
    ContentCluster,
    DocumentObservation,
    DocumentRelation,
    EventStatusObservation,
    ExternalAuditEvent,
    ExternalDocument,
    ExternalEvent,
    ExternalSourceCursor,
    SourceDefinition,
    SourceReliabilityProfile,
)
from monster.storage.models import (
    ExternalAuditEventRow,
    ExternalClaimCandidateRow,
    ExternalClaimOutcomeRow,
    ExternalClusterMembershipRow,
    ExternalCollectorHealthRow,
    ExternalContentClusterRow,
    ExternalDocumentObservationRow,
    ExternalDocumentRelationRow,
    ExternalDocumentRow,
    ExternalEventRow,
    ExternalEventStatusRow,
    ExternalReliabilityProfileRow,
    ExternalSourceCursorRow,
    ExternalSourceRow,
)


T = TypeVar("T")


def _payload(value) -> dict[str, Any]:
    return value.model_dump(mode="json")


class SQLAlchemyIntelligenceRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def _insert_ignore(self, row_type, values: dict[str, Any], key: list[str]) -> bool:
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind is not None else ""
            if dialect in {"postgresql", "sqlite"}:
                statement = (pg_insert(row_type) if dialect == "postgresql" else sqlite_insert(row_type)).values(**values)
                result = await session.execute(statement.on_conflict_do_nothing(index_elements=key))
                return bool(result.rowcount)
            identity = tuple(values[name] for name in key)
            if await session.get(row_type, identity[0] if len(identity) == 1 else identity) is not None:
                return False
            session.add(row_type(**values))
            return True

    async def _all(self, row_type, *order_by) -> list[Any]:
        async with self._sessions() as session:
            return list((await session.scalars(select(row_type).order_by(*order_by))).all())

    async def register_source(self, source: SourceDefinition) -> bool:
        existing = await self.get_source(source.source_id)
        if existing is not None:
            if existing.config_fingerprint != source.config_fingerprint:
                raise ValueError("source_id already registered with different config")
            return False
        return await self._insert_ignore(ExternalSourceRow, {
            "source_id": source.source_id,
            "source_type": source.source_type.value,
            "name": source.name,
            "canonical_domain": source.canonical_domain,
            "enabled": source.enabled,
            "priority": source.priority,
            "config_fingerprint": source.config_fingerprint,
            "payload": _payload(source),
            "created_at": source.created_at,
        }, ["source_id"])

    async def list_sources(self) -> list[SourceDefinition]:
        return [SourceDefinition.model_validate(row.payload) for row in await self._all(ExternalSourceRow, ExternalSourceRow.priority, ExternalSourceRow.source_id)]

    async def get_source(self, source_id: str) -> SourceDefinition | None:
        async with self._sessions() as session:
            row = await session.get(ExternalSourceRow, source_id)
        return SourceDefinition.model_validate(row.payload) if row else None

    async def save_document(self, document: ExternalDocument) -> bool:
        return await self._insert_ignore(ExternalDocumentRow, {
            "document_id": document.document_id,
            "source_id": document.source_id,
            "identity_fingerprint": document.identity_fingerprint,
            "content_hash": document.content_hash,
            "canonical_url": document.canonical_url,
            "published_at": document.published_at,
            "first_seen_at": document.first_seen_at,
            "observed_at": document.observed_at,
            "ingestion_mode": document.ingestion_mode.value,
            "status": document.status.value,
            "payload": _payload(document),
        }, ["document_id"])

    async def get_document(self, document_id: str) -> ExternalDocument | None:
        async with self._sessions() as session:
            row = await session.get(ExternalDocumentRow, document_id)
        return ExternalDocument.model_validate(row.payload) if row else None

    async def find_document_version(self, identity_fingerprint: str, content_hash: str) -> ExternalDocument | None:
        async with self._sessions() as session:
            row = await session.scalar(select(ExternalDocumentRow).where(
                ExternalDocumentRow.identity_fingerprint == identity_fingerprint,
                ExternalDocumentRow.content_hash == content_hash,
            ))
        return ExternalDocument.model_validate(row.payload) if row else None

    async def latest_document_for_identity(self, identity_fingerprint: str) -> ExternalDocument | None:
        async with self._sessions() as session:
            row = await session.scalar(select(ExternalDocumentRow).where(
                ExternalDocumentRow.identity_fingerprint == identity_fingerprint,
            ).order_by(ExternalDocumentRow.observed_at.desc(), ExternalDocumentRow.document_id.desc()).limit(1))
        return ExternalDocument.model_validate(row.payload) if row else None

    async def list_documents(self) -> list[ExternalDocument]:
        return [ExternalDocument.model_validate(row.payload) for row in await self._all(ExternalDocumentRow, ExternalDocumentRow.first_seen_at, ExternalDocumentRow.document_id)]

    async def document_counts_by_source(self) -> dict[str, int]:
        query = select(
            ExternalDocumentRow.source_id,
            func.count(ExternalDocumentRow.document_id),
        ).group_by(ExternalDocumentRow.source_id)
        async with self._sessions() as session:
            rows = (await session.execute(query)).all()
        return {source_id: int(count) for source_id, count in rows}

    async def append_observation(self, value: DocumentObservation) -> bool:
        return await self._insert_ignore(ExternalDocumentObservationRow, {
            "observation_id": value.observation_id, "document_id": value.document_id,
            "source_id": value.source_id, "observed_at": value.observed_at,
            "ingestion_mode": value.ingestion_mode.value, "payload": _payload(value),
        }, ["observation_id"])

    async def get_observation(self, observation_id: str) -> DocumentObservation | None:
        async with self._sessions() as session:
            row = await session.get(ExternalDocumentObservationRow, observation_id)
        return DocumentObservation.model_validate(row.payload) if row else None

    async def list_observations(self) -> list[DocumentObservation]:
        return [DocumentObservation.model_validate(row.payload) for row in await self._all(ExternalDocumentObservationRow, ExternalDocumentObservationRow.observed_at, ExternalDocumentObservationRow.observation_id)]

    async def save_cluster(self, value: ContentCluster) -> bool:
        return await self._insert_ignore(ExternalContentClusterRow, {
            "cluster_id": value.cluster_id, "created_at": value.created_at,
            "fingerprint": value.fingerprint, "payload": _payload(value),
        }, ["cluster_id"])

    async def list_clusters(self) -> list[ContentCluster]:
        return [ContentCluster.model_validate(row.payload) for row in await self._all(ExternalContentClusterRow, ExternalContentClusterRow.created_at, ExternalContentClusterRow.cluster_id)]

    async def add_cluster_member(self, value: ClusterMembership) -> bool:
        return await self._insert_ignore(ExternalClusterMembershipRow, {
            "cluster_id": value.cluster_id, "document_id": value.document_id,
            "independence_group": value.independence_group, "created_at": value.created_at,
            "payload": _payload(value),
        }, ["cluster_id", "document_id"])

    async def list_cluster_members(self, cluster_id: str | None = None) -> list[ClusterMembership]:
        query = select(ExternalClusterMembershipRow)
        if cluster_id is not None:
            query = query.where(ExternalClusterMembershipRow.cluster_id == cluster_id)
        query = query.order_by(ExternalClusterMembershipRow.created_at, ExternalClusterMembershipRow.document_id)
        async with self._sessions() as session:
            rows = (await session.scalars(query)).all()
        return [ClusterMembership.model_validate(row.payload) for row in rows]

    async def append_relation(self, value: DocumentRelation) -> bool:
        return await self._insert_ignore(ExternalDocumentRelationRow, {
            "relation_id": value.relation_id, "from_document_id": value.from_document_id,
            "to_document_id": value.to_document_id, "relation_type": value.relation_type.value,
            "created_at": value.created_at, "fingerprint": value.fingerprint,
            "payload": _payload(value),
        }, ["relation_id"])

    async def list_relations(self) -> list[DocumentRelation]:
        return [DocumentRelation.model_validate(row.payload) for row in await self._all(ExternalDocumentRelationRow, ExternalDocumentRelationRow.created_at, ExternalDocumentRelationRow.relation_id)]

    async def save_claim(self, value: ClaimCandidate) -> bool:
        return await self._insert_ignore(ExternalClaimCandidateRow, {
            "claim_id": value.claim_id, "document_id": value.document_id,
            "source_id": value.source_id, "claim_category": value.claim_category.value,
            "created_at": value.created_at, "fingerprint": value.fingerprint,
            "payload": _payload(value),
        }, ["claim_id"])

    async def list_claims(self) -> list[ClaimCandidate]:
        return [ClaimCandidate.model_validate(row.payload) for row in await self._all(ExternalClaimCandidateRow, ExternalClaimCandidateRow.created_at, ExternalClaimCandidateRow.claim_id)]

    async def append_claim_outcome(self, value: ClaimOutcome) -> bool:
        return await self._insert_ignore(ExternalClaimOutcomeRow, {
            "outcome_id": value.outcome_id, "claim_id": value.claim_id,
            "status": value.status.value, "resolved_at": value.resolved_at,
            "fingerprint": value.fingerprint, "payload": _payload(value),
        }, ["outcome_id"])

    async def list_claim_outcomes(self) -> list[ClaimOutcome]:
        return [ClaimOutcome.model_validate(row.payload) for row in await self._all(ExternalClaimOutcomeRow, ExternalClaimOutcomeRow.resolved_at, ExternalClaimOutcomeRow.outcome_id)]

    async def save_event(self, value: ExternalEvent) -> bool:
        return await self._insert_ignore(ExternalEventRow, {
            "event_id": value.event_id, "event_type": value.event_type.value,
            "event_time": value.event_time, "first_known_publication_time": value.first_known_publication_time,
            "first_seen_by_monster": value.first_seen_by_monster,
            "initial_status": value.initial_status.value, "fingerprint": value.fingerprint,
            "payload": _payload(value),
        }, ["event_id"])

    async def get_event(self, event_id: str) -> ExternalEvent | None:
        async with self._sessions() as session:
            row = await session.get(ExternalEventRow, event_id)
        return ExternalEvent.model_validate(row.payload) if row else None

    async def list_events(self) -> list[ExternalEvent]:
        return [ExternalEvent.model_validate(row.payload) for row in await self._all(ExternalEventRow, ExternalEventRow.first_seen_by_monster, ExternalEventRow.event_id)]

    async def append_event_status(self, value: EventStatusObservation) -> bool:
        return await self._insert_ignore(ExternalEventStatusRow, {
            "status_observation_id": value.status_observation_id, "event_id": value.event_id,
            "status": value.status.value, "observed_at": value.observed_at,
            "fingerprint": value.fingerprint, "payload": _payload(value),
        }, ["status_observation_id"])

    async def list_event_statuses(self) -> list[EventStatusObservation]:
        return [EventStatusObservation.model_validate(row.payload) for row in await self._all(ExternalEventStatusRow, ExternalEventStatusRow.observed_at, ExternalEventStatusRow.status_observation_id)]

    async def save_reliability_profile(self, value: SourceReliabilityProfile) -> bool:
        return await self._insert_ignore(ExternalReliabilityProfileRow, {
            "profile_id": value.profile_id, "source_id": value.source_id,
            "claim_category": value.claim_category.value, "sample_size": value.sample_size,
            "calculated_at": value.calculated_at, "fingerprint": value.fingerprint,
            "payload": _payload(value),
        }, ["profile_id"])

    async def list_reliability_profiles(self) -> list[SourceReliabilityProfile]:
        return [SourceReliabilityProfile.model_validate(row.payload) for row in await self._all(ExternalReliabilityProfileRow, ExternalReliabilityProfileRow.calculated_at, ExternalReliabilityProfileRow.profile_id)]

    async def get_cursor(self, source_id: str) -> ExternalSourceCursor | None:
        async with self._sessions() as session:
            row = await session.get(ExternalSourceCursorRow, source_id)
        return ExternalSourceCursor.model_validate(row.payload) if row else None

    async def upsert_cursor(self, value: ExternalSourceCursor) -> None:
        values = {
            "source_id": value.source_id, "last_seen_document": value.last_seen_document,
            "last_successful_poll": value.last_successful_poll,
            "last_live_observation": value.last_live_observation,
            "coverage_start": value.coverage_start, "coverage_end": value.coverage_end,
            "backfill_status": value.backfill_status.value, "health": value.health.value,
            "payload": _payload(value),
        }
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind is not None else ""
            statement = (pg_insert(ExternalSourceCursorRow) if dialect == "postgresql" else sqlite_insert(ExternalSourceCursorRow)).values(**values)
            await session.execute(statement.on_conflict_do_update(index_elements=["source_id"], set_={name: getattr(statement.excluded, name) for name in values if name != "source_id"}))

    async def upsert_health(self, value: CollectorHealth) -> None:
        values = {"source_id": value.source_id, "state": value.state.value, "checked_at": value.checked_at, "payload": _payload(value)}
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind is not None else ""
            statement = (pg_insert(ExternalCollectorHealthRow) if dialect == "postgresql" else sqlite_insert(ExternalCollectorHealthRow)).values(**values)
            await session.execute(statement.on_conflict_do_update(index_elements=["source_id"], set_={name: getattr(statement.excluded, name) for name in values if name != "source_id"}))

    async def list_health(self) -> list[CollectorHealth]:
        return [CollectorHealth.model_validate(row.payload) for row in await self._all(ExternalCollectorHealthRow, ExternalCollectorHealthRow.source_id)]

    async def append_audit(self, value: ExternalAuditEvent) -> bool:
        return await self._insert_ignore(ExternalAuditEventRow, {
            "audit_id": value.audit_id, "event_type": value.event_type.value,
            "source_id": value.source_id, "object_id": value.object_id,
            "occurred_at": value.occurred_at, "fingerprint": value.fingerprint,
            "payload": _payload(value),
        }, ["audit_id"])

    async def list_audit(self) -> list[ExternalAuditEvent]:
        return [ExternalAuditEvent.model_validate(row.payload) for row in await self._all(ExternalAuditEventRow, ExternalAuditEventRow.occurred_at, ExternalAuditEventRow.audit_id)]
