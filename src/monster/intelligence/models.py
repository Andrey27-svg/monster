from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from monster.runtime.models import IngestionMode


EVENT_TAXONOMY_VERSION = "event-taxonomy-v1"


class IntelligenceModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class SourceType(StrEnum):
    OFFICIAL = "OFFICIAL"
    MEDIA = "MEDIA"
    SOCIAL = "SOCIAL"
    FORUM_COMMUNITY = "FORUM_COMMUNITY"
    MESSAGING = "MESSAGING"
    BLOG_ANALYST = "BLOG_ANALYST"
    AGGREGATOR = "AGGREGATOR"


class FetchMethod(StrEnum):
    RSS = "RSS"
    ATOM = "ATOM"
    PUBLIC_API = "PUBLIC_API"
    UNSUPPORTED = "UNSUPPORTED"


class OfficialStatus(StrEnum):
    OFFICIAL = "OFFICIAL"
    INDEPENDENT = "INDEPENDENT"
    UNKNOWN = "UNKNOWN"


class BackfillCapability(StrEnum):
    BOUNDED_FEED = "BOUNDED_FEED"
    COMPLETE = "COMPLETE"
    NOT_SUPPORTED = "NOT_SUPPORTED"


class BackfillStatus(StrEnum):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    UNAVAILABLE = "UNAVAILABLE"
    NOT_SUPPORTED = "NOT_SUPPORTED"
    RATE_LIMITED = "RATE_LIMITED"
    FAILED = "FAILED"


class SourceHealthState(StrEnum):
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    STALE = "STALE"
    RATE_LIMITED = "RATE_LIMITED"
    AUTH_UNSUPPORTED = "AUTH_UNSUPPORTED"
    BLOCKED = "BLOCKED"
    UNAVAILABLE = "UNAVAILABLE"
    RECOVERING = "RECOVERING"
    DISABLED = "DISABLED"


class DocumentStatus(StrEnum):
    ACTIVE = "ACTIVE"
    UPDATED = "UPDATED"
    CORRECTED = "CORRECTED"
    RETRACTED = "RETRACTED"
    QUARANTINED_FUTURE_TIME = "QUARANTINED_FUTURE_TIME"
    REJECTED_OVERSIZED = "REJECTED_OVERSIZED"
    MALFORMED = "MALFORMED"


class RelationType(StrEnum):
    CITES = "CITES"
    DERIVED_FROM = "DERIVED_FROM"
    LIKELY_COPY = "LIKELY_COPY"
    UPDATE_OF = "UPDATE_OF"
    CORRECTION_OF = "CORRECTION_OF"
    REPOST_OF = "REPOST_OF"
    UNKNOWN_RELATION = "UNKNOWN_RELATION"


class PrimarySourceStatus(StrEnum):
    PRIMARY_CONFIRMED = "PRIMARY_CONFIRMED"
    PRIMARY_LIKELY = "PRIMARY_LIKELY"
    PRIMARY_UNKNOWN = "PRIMARY_UNKNOWN"


class ClaimKind(StrEnum):
    FACTUAL_CLAIM = "FACTUAL_CLAIM"
    FORECAST = "FORECAST"
    OPINION = "OPINION"
    RUMOR = "RUMOR"
    INTERPRETATION = "INTERPRETATION"
    UNSTRUCTURED_CLAIM_CANDIDATE = "UNSTRUCTURED_CLAIM_CANDIDATE"


class ClaimCategory(StrEnum):
    LISTING = "LISTING"
    DELISTING = "DELISTING"
    NETWORK_OUTAGE = "NETWORK_OUTAGE"
    NETWORK_RECOVERY = "NETWORK_RECOVERY"
    SECURITY_INCIDENT = "SECURITY_INCIDENT"
    EXPLOIT = "EXPLOIT"
    HACK = "HACK"
    VULNERABILITY = "VULNERABILITY"
    PROTOCOL_UPGRADE = "PROTOCOL_UPGRADE"
    TOKEN_UNLOCK = "TOKEN_UNLOCK"
    REGULATORY_ACTION = "REGULATORY_ACTION"
    LEGAL_ACTION = "LEGAL_ACTION"
    ETF_FUND_FLOW_EVENT = "ETF_FUND_FLOW_EVENT"
    MACRO_EVENT = "MACRO_EVENT"
    PARTNERSHIP = "PARTNERSHIP"
    PRODUCT_RELEASE = "PRODUCT_RELEASE"
    EXCHANGE_OUTAGE = "EXCHANGE_OUTAGE"
    EXCHANGE_RECOVERY = "EXCHANGE_RECOVERY"
    PROJECT_ANNOUNCEMENT = "PROJECT_ANNOUNCEMENT"
    GOVERNANCE_EVENT = "GOVERNANCE_EVENT"
    RUMOR = "RUMOR"
    CORRECTION = "CORRECTION"
    OTHER = "OTHER"
    UNKNOWN = "UNKNOWN"


class ExtractionMethod(StrEnum):
    STRUCTURED_FEED = "STRUCTURED_FEED"
    DETERMINISTIC_RULE = "DETERMINISTIC_RULE"
    UNSTRUCTURED = "UNSTRUCTURED"


class EventStatus(StrEnum):
    UNCONFIRMED = "UNCONFIRMED"
    PARTIALLY_CONFIRMED = "PARTIALLY_CONFIRMED"
    CONFIRMED = "CONFIRMED"
    CONTRADICTED = "CONTRADICTED"
    CORRECTED = "CORRECTED"
    RETRACTED = "RETRACTED"
    EXPIRED = "EXPIRED"
    UNKNOWN = "UNKNOWN"


class ClaimOutcomeStatus(StrEnum):
    CONFIRMED = "CONFIRMED"
    CONTRADICTED = "CONTRADICTED"
    CORRECTED = "CORRECTED"
    RETRACTED = "RETRACTED"
    UNRESOLVED = "UNRESOLVED"


class AffectedScope(StrEnum):
    ASSET = "ASSET"
    ECOSYSTEM = "ECOSYSTEM"
    EXCHANGE = "EXCHANGE"
    MARKET_WIDE = "MARKET_WIDE"
    MACRO = "MACRO"
    UNKNOWN = "UNKNOWN"


class HistoricalMode(StrEnum):
    MONSTER_KNOWN_AT_TIME = "MONSTER_KNOWN_AT_TIME"
    HISTORICAL_RESEARCH = "HISTORICAL_RESEARCH"


class AuditEventType(StrEnum):
    SOURCE_REGISTERED = "SOURCE_REGISTERED"
    DOCUMENT_FIRST_SEEN = "DOCUMENT_FIRST_SEEN"
    DOCUMENT_UPDATED = "DOCUMENT_UPDATED"
    CLUSTER_CREATED = "CLUSTER_CREATED"
    PRIMARY_SOURCE_CHANGED = "PRIMARY_SOURCE_CHANGED"
    CLAIM_EXTRACTED = "CLAIM_EXTRACTED"
    CLAIM_RESOLVED = "CLAIM_RESOLVED"
    EVENT_CREATED = "EVENT_CREATED"
    EVENT_CORRECTED = "EVENT_CORRECTED"
    SOURCE_HEALTH_DEGRADED = "SOURCE_HEALTH_DEGRADED"
    BACKFILL_COMPLETED = "BACKFILL_COMPLETED"


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        raise ValueError("intelligence timestamps must be timezone-aware")
    return value.astimezone(UTC)


class SourceDefinition(IntelligenceModel):
    source_id: str
    source_type: SourceType
    name: str
    canonical_domain: str
    feed_url: str | None = None
    allowed_domains: tuple[str, ...] = ()
    language: str = "en"
    region: str | None = None
    fetch_method: FetchMethod
    enabled: bool = True
    priority: int = Field(default=100, ge=0, le=1000)
    official_status: OfficialStatus = OfficialStatus.UNKNOWN
    polling_interval_seconds: int = Field(default=300, ge=30, le=86400)
    backfill_capability: BackfillCapability = BackfillCapability.BOUNDED_FEED
    terms_access_notes: str = "public structured feed"
    created_at: datetime
    version: str = "source-v1"
    config_fingerprint: str

    _created_utc = field_validator("created_at")(_utc)


class ExternalSourceCursor(IntelligenceModel):
    source_id: str
    last_seen_document: str | None = None
    last_successful_poll: datetime | None = None
    last_live_observation: datetime | None = None
    backfill_cursor: str | None = None
    coverage_start: datetime | None = None
    coverage_end: datetime | None = None
    backfill_status: BackfillStatus = BackfillStatus.NOT_SUPPORTED
    health: SourceHealthState = SourceHealthState.RECOVERING
    version: str = "external-cursor-v1"

    @field_validator("last_successful_poll", "last_live_observation", "coverage_start", "coverage_end")
    @classmethod
    def timestamps_utc(cls, value: datetime | None) -> datetime | None:
        return _utc(value)


class ExternalDocument(IntelligenceModel):
    document_id: str
    source_id: str
    source_document_id: str | None = None
    canonical_url: str
    title: str
    raw_text: str
    normalized_text: str
    author_identity: str | None = None
    published_at: datetime | None = None
    updated_at: datetime | None = None
    first_seen_at: datetime
    observed_at: datetime
    ingested_at: datetime
    ingestion_mode: IngestionMode
    language: str
    content_hash: str
    identity_fingerprint: str
    source_version: str
    collector_version: str
    normalization_version: str
    fetch_fingerprint: str
    cited_urls: tuple[str, ...] = ()
    status: DocumentStatus = DocumentStatus.ACTIVE

    @field_validator("published_at", "updated_at", "first_seen_at", "observed_at", "ingested_at")
    @classmethod
    def timestamps_utc(cls, value: datetime | None) -> datetime | None:
        return _utc(value)


class DocumentObservation(IntelligenceModel):
    observation_id: str
    document_id: str
    source_id: str
    observed_at: datetime
    ingested_at: datetime
    ingestion_mode: IngestionMode
    content_hash: str
    fetch_fingerprint: str
    status: DocumentStatus

    _observed_utc = field_validator("observed_at", "ingested_at")(_utc)


class ContentCluster(IntelligenceModel):
    cluster_id: str
    created_at: datetime
    similarity_method: str
    similarity_version: str
    primary_document_id: str | None = None
    primary_status: PrimarySourceStatus = PrimarySourceStatus.PRIMARY_UNKNOWN
    fingerprint: str

    _created_utc = field_validator("created_at")(_utc)


class ClusterMembership(IntelligenceModel):
    cluster_id: str
    document_id: str
    similarity: float = Field(ge=0, le=1)
    independence_group: str
    relation_hint: RelationType
    created_at: datetime

    _created_utc = field_validator("created_at")(_utc)


class DocumentRelation(IntelligenceModel):
    relation_id: str
    from_document_id: str
    to_document_id: str
    relation_type: RelationType
    confidence: float = Field(ge=0, le=1)
    evidence: str
    created_at: datetime
    fingerprint: str

    _created_utc = field_validator("created_at")(_utc)


class ClaimCandidate(IntelligenceModel):
    claim_id: str
    document_id: str
    source_id: str
    claim_kind: ClaimKind
    claim_category: ClaimCategory
    subject_entities: tuple[str, ...] = ()
    affected_symbols: tuple[str, ...] = ()
    predicate: str
    object_value: str | None = None
    event_time: datetime | None = None
    claim_text_reference: str
    extraction_method: ExtractionMethod
    extraction_quality: float = Field(ge=0, le=1)
    fingerprint: str
    version: str = "claim-rules-v1"
    created_at: datetime

    @field_validator("event_time", "created_at")
    @classmethod
    def timestamps_utc(cls, value: datetime | None) -> datetime | None:
        return _utc(value)


class ClaimOutcome(IntelligenceModel):
    outcome_id: str
    claim_id: str
    status: ClaimOutcomeStatus
    evidence_document_ids: tuple[str, ...]
    resolved_at: datetime
    reason: str
    fingerprint: str

    _resolved_utc = field_validator("resolved_at")(_utc)


class ExternalEvent(IntelligenceModel):
    event_id: str
    event_family_id: str
    event_type: ClaimCategory
    event_time: datetime | None = None
    first_known_publication_time: datetime | None = None
    first_seen_by_monster: datetime
    affected_entities: tuple[str, ...] = ()
    affected_symbols: tuple[str, ...] = ()
    affected_scope: AffectedScope = AffectedScope.UNKNOWN
    source_cluster_id: str
    primary_source_document_id: str | None = None
    primary_source_status: PrimarySourceStatus = PrimarySourceStatus.PRIMARY_UNKNOWN
    independent_confirmation_count: int = Field(ge=0)
    spread_count: int = Field(ge=1)
    initial_status: EventStatus
    reliability_dimensions: dict[str, Any] = Field(default_factory=dict)
    importance_dimensions: dict[str, Any] = Field(default_factory=dict)
    claim_ids: tuple[str, ...]
    taxonomy_version: str = EVENT_TAXONOMY_VERSION
    version: str = "event-v1"
    fingerprint: str
    created_at: datetime

    @field_validator("event_time", "first_known_publication_time", "first_seen_by_monster", "created_at")
    @classmethod
    def timestamps_utc(cls, value: datetime | None) -> datetime | None:
        return _utc(value)


class EventStatusObservation(IntelligenceModel):
    status_observation_id: str
    event_id: str
    status: EventStatus
    evidence_claim_ids: tuple[str, ...]
    observed_at: datetime
    reason: str
    fingerprint: str

    _observed_utc = field_validator("observed_at")(_utc)


class SourceReliabilityProfile(IntelligenceModel):
    profile_id: str
    source_id: str
    claim_category: ClaimCategory
    observed_claims: int = Field(ge=0)
    confirmed_claims: int = Field(ge=0)
    contradicted_claims: int = Field(ge=0)
    corrected_claims: int = Field(ge=0)
    original_claims: int = Field(ge=0)
    copied_claims: int = Field(ge=0)
    median_timeliness_seconds: float | None = None
    sample_size: int = Field(ge=0)
    correction_rate: float | None = Field(default=None, ge=0, le=1)
    originality_rate: float | None = Field(default=None, ge=0, le=1)
    version: str = "reliability-v1"
    fingerprint: str
    calculated_at: datetime

    _calculated_utc = field_validator("calculated_at")(_utc)


class CollectorHealth(IntelligenceModel):
    source_id: str
    state: SourceHealthState
    checked_at: datetime
    last_successful_poll: datetime | None = None
    consecutive_failures: int = Field(default=0, ge=0)
    requests: int = Field(default=0, ge=0)
    retries: int = Field(default=0, ge=0)
    rate_limit_events: int = Field(default=0, ge=0)
    detail: str | None = None

    @field_validator("checked_at", "last_successful_poll")
    @classmethod
    def timestamps_utc(cls, value: datetime | None) -> datetime | None:
        return _utc(value)


class ExternalAuditEvent(IntelligenceModel):
    audit_id: str
    event_type: AuditEventType
    source_id: str | None = None
    object_id: str | None = None
    occurred_at: datetime
    detail: dict[str, Any] = Field(default_factory=dict)
    fingerprint: str

    _occurred_utc = field_validator("occurred_at")(_utc)


class ExternalIntelligenceSnapshot(IntelligenceModel):
    as_of: datetime
    mode: HistoricalMode
    documents: tuple[ExternalDocument, ...]
    claims: tuple[ClaimCandidate, ...]
    events: tuple[ExternalEvent, ...]
    event_statuses: dict[str, EventStatus]
    source_health: tuple[CollectorHealth, ...]
    fingerprint: str
    version: str = "external-snapshot-v1"

    _as_of_utc = field_validator("as_of")(_utc)


class EvidenceBundle(IntelligenceModel):
    as_of: datetime
    event: ExternalEvent
    claims: tuple[ClaimCandidate, ...]
    documents: tuple[ExternalDocument, ...]
    relations: tuple[DocumentRelation, ...]
    reliability_profiles: tuple[SourceReliabilityProfile, ...]
    untrusted_text_boundary: bool = True
    fingerprint: str

    _as_of_utc = field_validator("as_of")(_utc)


class IntelligenceStatus(IntelligenceModel):
    state: SourceHealthState
    current: bool
    affects_market_readiness: bool = False
    enabled_sources: int
    healthy_sources: int
    degraded_sources: int
    backfill_complete: int
    backfill_partial: int
    documents: int
    claims: int
    events: int
    duplicates: int
    requests: int
    retries: int
    rate_limit_events: int
    warnings: tuple[str, ...] = ()
