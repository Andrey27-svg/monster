from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


AGENT_PROTOCOL_VERSION = "agent-sandbox-v1"
TEMPORAL_POLICY_VERSION = "temporal-integrity-v1"


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("agent timestamps must be timezone-aware")
    return value.astimezone(UTC)


class AgentRole(StrEnum):
    BULL_AGENT = "BULL_AGENT"
    BEAR_AGENT = "BEAR_AGENT"
    NEWS_AGENT = "NEWS_AGENT"
    SOURCE_AGENT = "SOURCE_AGENT"
    SKEPTIC_AGENT = "SKEPTIC_AGENT"
    COORDINATOR = "COORDINATOR"


class EvidenceKind(StrEnum):
    THESIS = "THESIS"
    MARKET = "MARKET"
    FEATURE = "FEATURE"
    SCANNER = "SCANNER"
    DECISION = "DECISION"
    RISK_SUMMARY = "RISK_SUMMARY"
    REGIME = "REGIME"
    SHOCK = "SHOCK"
    CROSS_EXCHANGE = "CROSS_EXCHANGE"
    EVENT = "EVENT"
    CLAIM = "CLAIM"
    SOURCE = "SOURCE"
    CONTRADICTION = "CONTRADICTION"
    AUTOPSY_HYPOTHESIS = "AUTOPSY_HYPOTHESIS"
    COVERAGE = "COVERAGE"
    TRADE_OUTCOME = "TRADE_OUTCOME"
    PNL = "PNL"
    MAE_MFE = "MAE_MFE"
    BENCHMARK = "BENCHMARK"
    AUTOPSY_RESULT = "AUTOPSY_RESULT"


class EvidenceLayer(StrEnum):
    PRE_DECISION = "PRE_DECISION_EVIDENCE"
    POST_DECISION_OUTCOME = "POST_DECISION_OUTCOME"


class ResearchMode(StrEnum):
    SYNTHETIC = "SYNTHETIC"
    RETROSPECTIVE_AUTOPSY = "RETROSPECTIVE_AUTOPSY"
    FORWARD_EVIDENCE = "FORWARD_EVIDENCE"


class KnowledgeMode(StrEnum):
    LIVE_KNOWLEDGE = "LIVE_KNOWLEDGE"
    RETROSPECTIVE_RESEARCH = "RETROSPECTIVE_RESEARCH"
    MARKET_ONLY = "MARKET_ONLY"


class EvidenceStrength(StrEnum):
    INSUFFICIENT = "INSUFFICIENT"
    VERY_WEAK = "VERY_WEAK"
    WEAK = "WEAK"
    MODERATE = "MODERATE"
    STRONG = "STRONG"
    VERY_STRONG = "VERY_STRONG"


class ClaimClassification(StrEnum):
    SUPPORTED = "SUPPORTED"
    UNSUPPORTED = "UNSUPPORTED"
    UNKNOWN = "UNKNOWN"


class OpinionStatus(StrEnum):
    SUCCEEDED = "SUCCEEDED"
    ABSTAIN = "ABSTAIN"
    FAILED = "FAILED"
    INVALID_OUTPUT = "INVALID_OUTPUT"
    INVALID_EVIDENCE_REFERENCE = "INVALID_EVIDENCE_REFERENCE"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    PROVIDER_DISABLED = "PROVIDER_DISABLED"


class RunStatus(StrEnum):
    COMPLETED = "COMPLETED"
    DEGRADED = "DEGRADED"
    FAILED = "FAILED"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    REJECTED_FUTURE_EVIDENCE = "REJECTED_FUTURE_EVIDENCE"
    REJECTED_TEMPORAL_INTEGRITY = "REJECTED_TEMPORAL_INTEGRITY"
    PROVIDER_DISABLED = "PROVIDER_DISABLED"


class ConclusionState(StrEnum):
    INTERESTING = "INTERESTING"
    MIXED = "MIXED"
    WEAK = "WEAK"
    CONFLICTED = "CONFLICTED"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    AVOID_RESEARCH_THESIS = "AVOID_RESEARCH_THESIS"


class AgentReadiness(StrEnum):
    DISABLED = "DISABLED"
    READY = "READY"
    DEGRADED = "DEGRADED"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    BUDGET_BLOCKED = "BUDGET_BLOCKED"
    PROVIDER_DISABLED = "PROVIDER_DISABLED"


class Capability(StrEnum):
    READ_BOUNDED_EVIDENCE = "READ_BOUNDED_EVIDENCE"
    WRITE_AGENT_OPINION = "WRITE_AGENT_OPINION"
    WRITE_RESEARCH_RUN = "WRITE_RESEARCH_RUN"


class EvidenceItem(FrozenModel):
    evidence_id: str = Field(pattern=r"^EVD-[A-Z_]+-[0-9A-F]{12}$")
    kind: EvidenceKind
    source_object_id: str = Field(min_length=1, max_length=160)
    occurred_at: datetime | None = None
    known_at: datetime
    layer: EvidenceLayer = EvidenceLayer.PRE_DECISION
    summary: str = Field(min_length=1, max_length=1000)
    attributes: dict[str, Any] = Field(default_factory=dict)
    untrusted_source_content: str | None = Field(default=None, max_length=1000)
    backfilled: bool = False
    independent_origin_id: str | None = Field(default=None, max_length=160)
    priority: int = Field(default=0, ge=0, le=100)
    fingerprint: str = Field(min_length=64, max_length=64)

    _times = field_validator("occurred_at", "known_at")(_utc)


class PreparedEvidenceBundle(FrozenModel):
    bundle_id: str
    subject_type: str = Field(min_length=1, max_length=50)
    subject_id: str = Field(min_length=1, max_length=160)
    subject: str = Field(min_length=1, max_length=500)
    symbol: str | None = Field(default=None, max_length=20)
    analysis_time: datetime
    as_of: datetime | None = None
    analysis_mode: ResearchMode
    knowledge_mode: KnowledgeMode
    evidence: tuple[EvidenceItem, ...]
    evidence_ids: tuple[str, ...]
    coverage_limitations: tuple[str, ...] = ()
    selection_notes: tuple[str, ...] = ()
    truncated: bool = False
    estimated_tokens: int = Field(ge=0)
    serialized_bytes: int = Field(ge=0)
    fingerprint: str = Field(min_length=64, max_length=64)
    sealed: bool = True
    temporal_policy_version: str = TEMPORAL_POLICY_VERSION
    capabilities: tuple[Capability, ...] = (
        Capability.READ_BOUNDED_EVIDENCE,
        Capability.WRITE_AGENT_OPINION,
        Capability.WRITE_RESEARCH_RUN,
    )

    _time = field_validator("analysis_time", "as_of")(_utc)

    @model_validator(mode="before")
    @classmethod
    def populate_as_of(cls, value: Any) -> Any:
        if isinstance(value, dict) and value.get("as_of") is None:
            value = dict(value)
            value["as_of"] = value.get("analysis_time")
        return value

    @model_validator(mode="after")
    def coherent(self) -> "PreparedEvidenceBundle":
        ids = tuple(item.evidence_id for item in self.evidence)
        if ids != self.evidence_ids or len(ids) != len(set(ids)):
            raise ValueError("evidence_ids must exactly match unique ordered evidence")
        if self.as_of != self.analysis_time:
            raise ValueError("as_of must equal analysis_time for agent research bundles")
        if self.knowledge_mode is KnowledgeMode.MARKET_ONLY:
            forbidden = {EvidenceKind.EVENT, EvidenceKind.CLAIM, EvidenceKind.SOURCE}
            if any(item.kind in forbidden for item in self.evidence):
                raise ValueError("MARKET_ONLY cannot contain external evidence")
        return self


class GroundedClaim(FrozenModel):
    text: str = Field(min_length=1, max_length=700)
    evidence_ids: tuple[str, ...] = Field(default=(), max_length=20)
    classification: ClaimClassification


class Contradiction(FrozenModel):
    description: str = Field(min_length=1, max_length=700)
    opinion_ids: tuple[str, ...] = Field(default=(), max_length=10)
    evidence_ids: tuple[str, ...] = Field(default=(), max_length=20)
    genuine_conflict: bool


class ProviderOutput(FrozenModel):
    status: OpinionStatus
    summary: str = Field(min_length=1, max_length=1400)
    claims: tuple[GroundedClaim, ...] = Field(default=(), max_length=30)
    evidence_for_ids: tuple[str, ...] = Field(default=(), max_length=50)
    evidence_against_ids: tuple[str, ...] = Field(default=(), max_length=50)
    missing_evidence: tuple[str, ...] = Field(default=(), max_length=30)
    uncertainties: tuple[str, ...] = Field(default=(), max_length=30)
    invalidation_conditions: tuple[str, ...] = Field(default=(), max_length=20)
    contradictions: tuple[Contradiction, ...] = Field(default=(), max_length=20)
    strength: EvidenceStrength
    coordinator_state: ConclusionState | None = None
    skeptic_flags: tuple[str, ...] = Field(default=(), max_length=30)


class AgentOpinion(FrozenModel):
    opinion_id: str
    run_id: str
    agent_role: AgentRole
    subject: str
    summary: str
    claims: tuple[GroundedClaim, ...]
    evidence_for_ids: tuple[str, ...]
    evidence_against_ids: tuple[str, ...]
    unsupported_claims: tuple[str, ...]
    missing_evidence: tuple[str, ...]
    contradictions: tuple[Contradiction, ...]
    uncertainties: tuple[str, ...]
    skeptic_flags: tuple[str, ...] = ()
    strength: EvidenceStrength
    invalidation_conditions: tuple[str, ...]
    status: OpinionStatus
    validation_errors: tuple[str, ...] = ()
    available_evidence_count: int = Field(ge=0)
    used_evidence_count: int = Field(ge=0)
    unsupported_claim_count: int = Field(ge=0)
    missing_information_count: int = Field(ge=0)
    valid_grounded_claim_count: int = Field(ge=0)
    invalid_evidence_reference_count: int = Field(ge=0)
    protocol_version: str
    model_provider: str
    model_name: str
    model_version: str
    prompt_version: str
    prompt_fingerprint: str
    input_fingerprint: str
    output_fingerprint: str
    latency_ms: float = Field(ge=0)
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)


class ResearchConclusion(FrozenModel):
    conclusion_id: str
    run_id: str
    overall_state: ConclusionState
    supporting_opinion_ids: tuple[str, ...]
    challenged_opinion_ids: tuple[str, ...]
    key_evidence_ids: tuple[str, ...]
    key_counterevidence_ids: tuple[str, ...]
    major_uncertainties: tuple[str, ...]
    missing_information: tuple[str, ...]
    consensus_points: tuple[str, ...]
    disagreement_points: tuple[str, ...]
    skeptic_flags: tuple[str, ...]
    conclusion_summary: str
    evidence_strength: EvidenceStrength
    invalidation_conditions: tuple[str, ...]
    panel_complete: bool
    consensus_is_not_truth: bool = True
    executable_action: None = None
    fingerprint: str


class ResearchUsage(FrozenModel):
    requests: int = Field(ge=0)
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cached_tokens: int = Field(default=0, ge=0)
    provider_latency_ms: float = Field(ge=0)
    total_latency_ms: float = Field(ge=0)
    estimated_cost: str | None = None


class AgentResearchRun(FrozenModel):
    run_id: str
    subject_type: str
    subject_id: str
    subject: str
    analysis_time: datetime
    analysis_mode: ResearchMode
    knowledge_mode: KnowledgeMode
    bundle_fingerprint: str
    bundle_evidence_ids: tuple[str, ...]
    bundle_serialized_bytes: int
    provider_config_fingerprint: str
    agent_protocol_version: str
    temporal_policy_version: str = "legacy-unvalidated"
    temporal_policy_fingerprint: str = "0" * 64
    status: RunStatus
    started_at: datetime
    completed_at: datetime
    opinion_ids: tuple[str, ...]
    conclusion_id: str
    failed_roles: tuple[AgentRole, ...]
    quality_metrics: dict[str, float | int]
    usage: ResearchUsage
    error_metadata: tuple[str, ...]
    fingerprint: str

    _times = field_validator("analysis_time", "started_at", "completed_at")(_utc)


class AgentAuditEvent(FrozenModel):
    audit_id: str
    run_id: str
    event_type: str = Field(min_length=1, max_length=50)
    occurred_at: datetime
    object_id: str | None = Field(default=None, max_length=160)
    detail: dict[str, Any] = Field(default_factory=dict)
    fingerprint: str

    _time = field_validator("occurred_at")(_utc)


class AgentRunResult(FrozenModel):
    run: AgentResearchRun
    opinions: tuple[AgentOpinion, ...]
    conclusion: ResearchConclusion
