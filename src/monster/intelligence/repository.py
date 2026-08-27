from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Protocol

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


class IntelligenceRepository(Protocol):
    async def register_source(self, source: SourceDefinition) -> bool: ...
    async def list_sources(self) -> list[SourceDefinition]: ...
    async def get_source(self, source_id: str) -> SourceDefinition | None: ...
    async def save_document(self, document: ExternalDocument) -> bool: ...
    async def get_document(self, document_id: str) -> ExternalDocument | None: ...
    async def find_document_version(self, identity_fingerprint: str, content_hash: str) -> ExternalDocument | None: ...
    async def latest_document_for_identity(self, identity_fingerprint: str) -> ExternalDocument | None: ...
    async def list_documents(self) -> list[ExternalDocument]: ...
    async def document_counts_by_source(self) -> dict[str, int]: ...
    async def append_observation(self, observation: DocumentObservation) -> bool: ...
    async def get_observation(self, observation_id: str) -> DocumentObservation | None: ...
    async def list_observations(self) -> list[DocumentObservation]: ...
    async def save_cluster(self, cluster: ContentCluster) -> bool: ...
    async def list_clusters(self) -> list[ContentCluster]: ...
    async def add_cluster_member(self, member: ClusterMembership) -> bool: ...
    async def list_cluster_members(self, cluster_id: str | None = None) -> list[ClusterMembership]: ...
    async def append_relation(self, relation: DocumentRelation) -> bool: ...
    async def list_relations(self) -> list[DocumentRelation]: ...
    async def save_claim(self, claim: ClaimCandidate) -> bool: ...
    async def list_claims(self) -> list[ClaimCandidate]: ...
    async def append_claim_outcome(self, outcome: ClaimOutcome) -> bool: ...
    async def list_claim_outcomes(self) -> list[ClaimOutcome]: ...
    async def save_event(self, event: ExternalEvent) -> bool: ...
    async def get_event(self, event_id: str) -> ExternalEvent | None: ...
    async def list_events(self) -> list[ExternalEvent]: ...
    async def append_event_status(self, status: EventStatusObservation) -> bool: ...
    async def list_event_statuses(self) -> list[EventStatusObservation]: ...
    async def save_reliability_profile(self, profile: SourceReliabilityProfile) -> bool: ...
    async def list_reliability_profiles(self) -> list[SourceReliabilityProfile]: ...
    async def get_cursor(self, source_id: str) -> ExternalSourceCursor | None: ...
    async def upsert_cursor(self, cursor: ExternalSourceCursor) -> None: ...
    async def upsert_health(self, health: CollectorHealth) -> None: ...
    async def list_health(self) -> list[CollectorHealth]: ...
    async def append_audit(self, event: ExternalAuditEvent) -> bool: ...
    async def list_audit(self) -> list[ExternalAuditEvent]: ...


class InMemoryIntelligenceRepository:
    def __init__(self) -> None:
        self.sources: dict[str, SourceDefinition] = {}
        self.documents: dict[str, ExternalDocument] = {}
        self.observations: dict[str, DocumentObservation] = {}
        self.clusters: dict[str, ContentCluster] = {}
        self.members: dict[tuple[str, str], ClusterMembership] = {}
        self.relations: dict[str, DocumentRelation] = {}
        self.claims: dict[str, ClaimCandidate] = {}
        self.claim_outcomes: dict[str, ClaimOutcome] = {}
        self.events: dict[str, ExternalEvent] = {}
        self.event_statuses: dict[str, EventStatusObservation] = {}
        self.profiles: dict[str, SourceReliabilityProfile] = {}
        self.cursors: dict[str, ExternalSourceCursor] = {}
        self.health: dict[str, CollectorHealth] = {}
        self.audit: dict[str, ExternalAuditEvent] = {}
        self._lock = asyncio.Lock()

    async def register_source(self, source: SourceDefinition) -> bool:
        async with self._lock:
            existing = self.sources.get(source.source_id)
            if existing is not None and existing.config_fingerprint != source.config_fingerprint:
                raise ValueError("source_id already registered with different config")
            self.sources[source.source_id] = source
            return existing is None

    async def list_sources(self) -> list[SourceDefinition]:
        return sorted(self.sources.values(), key=lambda item: (item.priority, item.source_id))

    async def get_source(self, source_id: str) -> SourceDefinition | None:
        return self.sources.get(source_id)

    async def save_document(self, document: ExternalDocument) -> bool:
        async with self._lock:
            existing = self.documents.get(document.document_id)
            if existing is not None and existing != document:
                raise ValueError("immutable external document conflict")
            self.documents[document.document_id] = document
            return existing is None

    async def get_document(self, document_id: str) -> ExternalDocument | None:
        return self.documents.get(document_id)

    async def find_document_version(self, identity_fingerprint: str, content_hash: str) -> ExternalDocument | None:
        return next((item for item in self.documents.values() if item.identity_fingerprint == identity_fingerprint and item.content_hash == content_hash), None)

    async def latest_document_for_identity(self, identity_fingerprint: str) -> ExternalDocument | None:
        values = [item for item in self.documents.values() if item.identity_fingerprint == identity_fingerprint]
        return max(values, key=lambda item: (item.observed_at, item.document_id)) if values else None

    async def list_documents(self) -> list[ExternalDocument]:
        return sorted(self.documents.values(), key=lambda item: (item.first_seen_at, item.document_id))

    async def document_counts_by_source(self) -> dict[str, int]:
        values: dict[str, int] = {}
        for item in self.documents.values():
            values[item.source_id] = values.get(item.source_id, 0) + 1
        return values

    async def append_observation(self, observation: DocumentObservation) -> bool:
        existing = self.observations.get(observation.observation_id)
        if existing is not None and existing != observation:
            raise ValueError("immutable document observation conflict")
        self.observations[observation.observation_id] = observation
        return existing is None

    async def get_observation(self, observation_id: str) -> DocumentObservation | None:
        return self.observations.get(observation_id)

    async def list_observations(self) -> list[DocumentObservation]:
        return sorted(self.observations.values(), key=lambda item: (item.observed_at, item.observation_id))

    async def save_cluster(self, cluster: ContentCluster) -> bool:
        existing = self.clusters.get(cluster.cluster_id)
        if existing is not None and existing != cluster:
            raise ValueError("immutable content cluster conflict")
        self.clusters[cluster.cluster_id] = cluster
        return existing is None

    async def list_clusters(self) -> list[ContentCluster]:
        return sorted(self.clusters.values(), key=lambda item: (item.created_at, item.cluster_id))

    async def add_cluster_member(self, member: ClusterMembership) -> bool:
        key = (member.cluster_id, member.document_id)
        existing = self.members.get(key)
        if existing is not None and existing != member:
            raise ValueError("immutable cluster membership conflict")
        self.members[key] = member
        return existing is None

    async def list_cluster_members(self, cluster_id: str | None = None) -> list[ClusterMembership]:
        values = self.members.values()
        if cluster_id is not None:
            values = (item for item in values if item.cluster_id == cluster_id)
        return sorted(values, key=lambda item: (item.created_at, item.document_id))

    async def append_relation(self, relation: DocumentRelation) -> bool:
        existing = self.relations.get(relation.relation_id)
        if existing is not None and existing != relation:
            raise ValueError("immutable document relation conflict")
        self.relations[relation.relation_id] = relation
        return existing is None

    async def list_relations(self) -> list[DocumentRelation]:
        return sorted(self.relations.values(), key=lambda item: (item.created_at, item.relation_id))

    async def save_claim(self, claim: ClaimCandidate) -> bool:
        existing = self.claims.get(claim.claim_id)
        if existing is not None and existing != claim:
            raise ValueError("immutable claim conflict")
        self.claims[claim.claim_id] = claim
        return existing is None

    async def list_claims(self) -> list[ClaimCandidate]:
        return sorted(self.claims.values(), key=lambda item: (item.created_at, item.claim_id))

    async def append_claim_outcome(self, outcome: ClaimOutcome) -> bool:
        existing = self.claim_outcomes.get(outcome.outcome_id)
        if existing is not None and existing != outcome:
            raise ValueError("immutable claim outcome conflict")
        self.claim_outcomes[outcome.outcome_id] = outcome
        return existing is None

    async def list_claim_outcomes(self) -> list[ClaimOutcome]:
        return sorted(self.claim_outcomes.values(), key=lambda item: (item.resolved_at, item.outcome_id))

    async def save_event(self, event: ExternalEvent) -> bool:
        existing = self.events.get(event.event_id)
        if existing is not None and existing != event:
            raise ValueError("immutable external event conflict")
        self.events[event.event_id] = event
        return existing is None

    async def get_event(self, event_id: str) -> ExternalEvent | None:
        return self.events.get(event_id)

    async def list_events(self) -> list[ExternalEvent]:
        return sorted(self.events.values(), key=lambda item: (item.first_seen_by_monster, item.event_id))

    async def append_event_status(self, status: EventStatusObservation) -> bool:
        existing = self.event_statuses.get(status.status_observation_id)
        if existing is not None and existing != status:
            raise ValueError("immutable event status conflict")
        self.event_statuses[status.status_observation_id] = status
        return existing is None

    async def list_event_statuses(self) -> list[EventStatusObservation]:
        return sorted(self.event_statuses.values(), key=lambda item: (item.observed_at, item.status_observation_id))

    async def save_reliability_profile(self, profile: SourceReliabilityProfile) -> bool:
        existing = self.profiles.get(profile.profile_id)
        if existing is not None and existing != profile:
            raise ValueError("immutable reliability profile conflict")
        self.profiles[profile.profile_id] = profile
        return existing is None

    async def list_reliability_profiles(self) -> list[SourceReliabilityProfile]:
        return sorted(self.profiles.values(), key=lambda item: (item.calculated_at, item.profile_id))

    async def get_cursor(self, source_id: str) -> ExternalSourceCursor | None:
        return self.cursors.get(source_id)

    async def upsert_cursor(self, cursor: ExternalSourceCursor) -> None:
        self.cursors[cursor.source_id] = cursor

    async def upsert_health(self, health: CollectorHealth) -> None:
        self.health[health.source_id] = health

    async def list_health(self) -> list[CollectorHealth]:
        return sorted(self.health.values(), key=lambda item: item.source_id)

    async def append_audit(self, event: ExternalAuditEvent) -> bool:
        existing = self.audit.get(event.audit_id)
        if existing is not None and existing != event:
            raise ValueError("immutable intelligence audit conflict")
        self.audit[event.audit_id] = event
        return existing is None

    async def list_audit(self) -> list[ExternalAuditEvent]:
        return sorted(self.audit.values(), key=lambda item: (item.occurred_at, item.audit_id))
