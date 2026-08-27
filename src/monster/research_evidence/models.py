from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from monster.common.fingerprint import fingerprint
from monster.market.models import Symbol


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class EvidenceProvenance(StrEnum):
    LIVE_OBSERVED = "LIVE_OBSERVED"
    BACKFILLED = "BACKFILLED"
    RECONSTRUCTED = "RECONSTRUCTED"


class KnowledgeMode(StrEnum):
    LIVE_RESEARCH_EVIDENCE = "LIVE_RESEARCH_EVIDENCE"
    HISTORICAL_RESEARCH_EVIDENCE = "HISTORICAL_RESEARCH_EVIDENCE"


class SnapshotState(StrEnum):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


class CollectorHealth(StrEnum):
    STARTING = "STARTING"
    ACTIVE = "ACTIVE"
    PARTIAL = "PARTIAL"
    DEGRADED = "DEGRADED"
    STOPPED = "STOPPED"
    ERROR = "ERROR"


class ComponentName(StrEnum):
    SPOT = "SPOT"
    MTF_5M = "MTF_5M"
    MTF_15M = "MTF_15M"
    MTF_1H = "MTF_1H"
    MTF_4H = "MTF_4H"
    MTF_1D = "MTF_1D"
    BREADTH = "BREADTH"
    RELATIVE_STRENGTH = "RELATIVE_STRENGTH"
    LEADERSHIP = "LEADERSHIP"
    FUNDING = "FUNDING"
    OPEN_INTEREST = "OPEN_INTEREST"
    BASIS = "BASIS"
    STABLECOINS = "STABLECOINS"


FULL_REQUIRED_COMPONENTS = frozenset(ComponentName)


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("research evidence timestamps must be timezone-aware")
    return value.astimezone(UTC)


class EvidenceComponent(FrozenModel):
    name: ComponentName
    evidence_available_at: datetime
    observed_at: datetime
    provenance: EvidenceProvenance
    stale: bool = False
    quality_valid: bool = True
    payload: dict[str, Any]
    fingerprint: str = Field(min_length=64, max_length=64)

    _times = field_validator("evidence_available_at", "observed_at")(_utc)

    @classmethod
    def build(cls, *, name: ComponentName, evidence_available_at: datetime,
              observed_at: datetime, provenance: EvidenceProvenance,
              payload: dict[str, Any], stale: bool = False,
              quality_valid: bool = True) -> EvidenceComponent:
        values = dict(name=name, evidence_available_at=evidence_available_at,
                      observed_at=observed_at, provenance=provenance, stale=stale,
                      quality_valid=quality_valid, payload=payload)
        return cls(**values, fingerprint=fingerprint(values))

    @model_validator(mode="after")
    def valid_fingerprint(self):
        if fingerprint(self.model_dump(mode="python", exclude={"fingerprint"})) != self.fingerprint:
            raise ValueError("research component fingerprint mismatch")
        return self


class MarketResearchSnapshot(FrozenModel):
    snapshot_id: str
    as_of: datetime
    recorded_at: datetime
    state: SnapshotState
    components: dict[str, EvidenceComponent]
    policy_version: str
    threshold_version: str
    builder_version: str
    component_fingerprints: dict[str, str]
    fingerprint: str = Field(min_length=64, max_length=64)

    _times = field_validator("as_of", "recorded_at")(_utc)

    @model_validator(mode="after")
    def valid_fingerprint(self):
        payload = self.model_dump(
            mode="python", exclude={"snapshot_id", "recorded_at", "fingerprint"}
        )
        if fingerprint(payload) != self.fingerprint:
            raise ValueError("market research snapshot fingerprint mismatch")
        return self


class ResearchEvidenceSnapshot(FrozenModel):
    snapshot_id: str
    market_snapshot_id: str
    symbol: Symbol
    as_of: datetime
    recorded_at: datetime
    state: SnapshotState
    knowledge_mode: KnowledgeMode
    components: dict[str, EvidenceComponent]
    coverage_flags: dict[str, bool]
    quality_flags: tuple[str, ...]
    provenance_breakdown: dict[str, int]
    policy_version: str
    threshold_version: str
    builder_version: str
    component_fingerprints: dict[str, str]
    fingerprint: str = Field(min_length=64, max_length=64)

    _times = field_validator("as_of", "recorded_at")(_utc)

    @model_validator(mode="after")
    def point_in_time_and_fingerprint(self):
        if any(value.evidence_available_at > self.as_of for value in self.components.values()):
            raise ValueError("future research evidence forbidden")
        # snapshot_id is the stable identity derived from this semantic payload;
        # excluding it avoids a circular hash while keeping identity verifiable.
        payload = self.model_dump(
            mode="python", exclude={"snapshot_id", "recorded_at", "fingerprint"}
        )
        if fingerprint(payload) != self.fingerprint:
            raise ValueError("research snapshot fingerprint mismatch")
        return self


class CollectorEvent(FrozenModel):
    event_id: str
    session_id: str
    event_type: str
    occurred_at: datetime
    detail: dict[str, Any] = Field(default_factory=dict)
    fingerprint: str = Field(min_length=64, max_length=64)

    _at = field_validator("occurred_at")(_utc)


class CollectorStatus(FrozenModel):
    health: CollectorHealth
    running: bool
    started_at: datetime | None = None
    last_snapshot_at: datetime | None = None
    last_complete_snapshot_at: datetime | None = None
    snapshots_total: int = 0
    snapshots_last_minute: int = 0
    snapshots_rolling_60s: int = 0
    latest_batch_size: int = 0
    counter_semantics: str = "rolling 60-second window; may include two minute batches"
    errors_total: int = 0
    consecutive_errors: int = 0
    last_error: str | None = None
    pending: int = 0
    latency_seconds: float | None = None
    dropped_events: int = 0
    affects_financial_readiness: bool = False
    gpu_enabled: bool = False

    _times = field_validator("started_at", "last_snapshot_at", "last_complete_snapshot_at")(
        lambda value: _utc(value) if value is not None else None
    )
