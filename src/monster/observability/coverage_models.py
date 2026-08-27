from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator

from monster.observability.models import MetricAvailability


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class CoverageQuality(StrEnum):
    INSUFFICIENT = "INSUFFICIENT"
    LIMITED = "LIMITED"
    MODERATE = "MODERATE"
    BROAD = "BROAD"


class CoverageMetric(FrozenModel):
    value: float | int | None = None
    availability: MetricAvailability
    source: str


class RuntimeSessionEvidence(FrozenModel):
    session_id: str
    started_at: datetime
    last_heartbeat: datetime
    ended_at: datetime | None = None
    clean_shutdown: bool
    startup_mode: str

    @field_validator("started_at", "last_heartbeat", "ended_at")
    @classmethod
    def utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("coverage timestamps must be timezone-aware")
        return value.astimezone(UTC)


class RuntimeTransitionEvidence(FrozenModel):
    session_id: str
    state: str
    occurred_at: datetime

    @field_validator("occurred_at")
    @classmethod
    def utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("coverage timestamps must be timezone-aware")
        return value.astimezone(UTC)


class ProvenanceEvidence(FrozenModel):
    ingestion_mode: str
    event_start: datetime
    event_end: datetime
    event_count: int = Field(ge=0)

    @field_validator("event_start", "event_end")
    @classmethod
    def utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("coverage timestamps must be timezone-aware")
        return value.astimezone(UTC)


class HourCoverage(FrozenModel):
    label: str
    calendar_seconds: int = Field(ge=0)
    live_seconds: int = Field(ge=0)
    coverage_percentage: float | None = Field(default=None, ge=0, le=100)


class ProvenanceCoverage(FrozenModel):
    mode: str
    events: int = Field(ge=0)
    ranges: int = Field(ge=0)
    source: str


class DecisionCoverage(FrozenModel):
    expected_cycles: int = Field(ge=0)
    expected_evaluations: int = Field(ge=0)
    observed_evaluations: int = Field(ge=0)
    complete_cycles: int = Field(ge=0)
    partial_cycles: int = Field(ge=0)
    missed_live_cycles: int = Field(ge=0)
    symbols_evaluated: tuple[str, ...] = ()
    coverage_percentage: float | None = Field(default=None, ge=0, le=100)


class ForwardCoverageSnapshot(FrozenModel):
    generated_at: datetime
    window: str
    window_start: datetime
    window_end: datetime
    experiment_id: str
    experiment_state: str
    sealed_at: datetime
    calendar_seconds: int = Field(ge=0)
    live_seconds: CoverageMetric
    offline_seconds: CoverageMetric
    degraded_seconds: CoverageMetric
    recovering_seconds: CoverageMetric
    backfilling_seconds: CoverageMetric
    catching_up_seconds: CoverageMetric
    financial_ready_seconds: CoverageMetric
    live_coverage_percentage: CoverageMetric
    financial_ready_coverage_percentage: CoverageMetric
    unknown_seconds: int = Field(ge=0)
    utc_hours: tuple[HourCoverage, ...]
    utc_groups: tuple[HourCoverage, ...]
    weekday_weekend: tuple[HourCoverage, ...]
    provenance: tuple[ProvenanceCoverage, ...]
    decision: DecisionCoverage
    completed_trades: int = Field(ge=0)
    open_trades: int = Field(ge=0)
    coverage_quality: CoverageQuality
    quality_reason: str
    limitations: tuple[str, ...] = ()

    @field_validator("generated_at", "window_start", "window_end", "sealed_at")
    @classmethod
    def utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("coverage timestamps must be timezone-aware")
        return value.astimezone(UTC)
