from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
import math
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from monster.common.fingerprint import fingerprint


class ResearchTrialCategory(StrEnum):
    RANDOMNESS = "RANDOMNESS"
    ENTRY_TIMING = "ENTRY_TIMING"
    EXIT = "EXIT"
    REGIME = "REGIME"
    COSTS = "COSTS"
    CORRELATION = "CORRELATION"
    REENTRY = "REENTRY"
    OPPORTUNITY = "OPPORTUNITY"
    OTHER = "OTHER"


class TrialStatus(StrEnum):
    DRAFT = "DRAFT"
    SEALED = "SEALED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    INVALIDATED = "INVALIDATED"


class EvidenceClass(StrEnum):
    SCIENTIFIC = "SCIENTIFIC"
    DEVELOPMENT = "DEVELOPMENT"


class EvidenceMarker(StrEnum):
    SCIENTIFIC_EVIDENCE = "SCIENTIFIC_EVIDENCE"
    NON_SCIENTIFIC = "NON_SCIENTIFIC"


class InvalidationReason(StrEnum):
    DATA_QUALITY = "DATA_QUALITY"
    LOOKAHEAD = "LOOKAHEAD"
    CONFIG_MISMATCH = "CONFIG_MISMATCH"
    CODE_MISMATCH = "CODE_MISMATCH"
    INFRASTRUCTURE_FAILURE = "INFRASTRUCTURE_FAILURE"
    PROTOCOL_VIOLATION = "PROTOCOL_VIOLATION"
    MANUAL_INVALIDATION = "MANUAL_INVALIDATION"


class IntegrityStatus(StrEnum):
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"


class WorkingTreeState(StrEnum):
    CLEAN = "CLEAN"
    DIRTY = "DIRTY"


def utc_now() -> datetime:
    return datetime.now(UTC)


_TRIAL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")


def validate_portable_value(value: Any, *, path: str = "value") -> Any:
    """Reject values for which canonical JSON is non-portable or ambiguous."""
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"{path} must not contain NaN or Infinity")
    if isinstance(value, Decimal) and not value.is_finite():
        raise ValueError(f"{path} must not contain NaN or Infinity")
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            raise ValueError(f"{path} keys must be strings")
        for key, item in value.items():
            validate_portable_value(item, path=f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            validate_portable_value(item, path=f"{path}[{index}]")
    return value


class ResearchTrial(BaseModel):
    model_config = ConfigDict(frozen=True)

    trial_id: str = Field(min_length=1, max_length=100)
    created_at: datetime
    title: str = Field(min_length=1)
    research_question: str = ""
    hypothesis: str = ""
    category: ResearchTrialCategory
    strategy_id: str = ""
    strategy_version: str = ""
    universe: tuple[str, ...] = ()
    period_start: datetime | None = None
    period_end: datetime | None = None
    dataset_reference: str = ""
    dataset_fingerprint: str = ""
    code_commit: str = ""
    working_tree_state: WorkingTreeState | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    config_fingerprint: str = ""
    primary_metric: str = ""
    secondary_metrics: tuple[str, ...] = ()
    success_criteria: str = ""
    failure_criteria: str = ""
    protocol_version: str = "research-trial-ledger-v1"
    master_seed: int | None = None
    notes: str = ""
    evidence_class: EvidenceClass = EvidenceClass.SCIENTIFIC
    evidence_marker: EvidenceMarker | None = None
    status: TrialStatus = TrialStatus.DRAFT
    trial_fingerprint: str | None = None

    @field_validator("trial_id")
    @classmethod
    def safe_trial_id(cls, value: str) -> str:
        if not _TRIAL_ID.fullmatch(value) or value in {".", ".."}:
            raise ValueError("trial_id must be a portable safe path component")
        return value

    @field_validator("created_at", "period_start", "period_end")
    @classmethod
    def normalize_time(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("trial timestamps must be timezone-aware")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def internal_consistency(self) -> "ResearchTrial":
        if len(set(self.universe)) != len(self.universe):
            raise ValueError("universe must not contain duplicates")
        validate_portable_value(self.config, path="config")
        if self.config_fingerprint and fingerprint(self.config) != self.config_fingerprint:
            raise ValueError("config fingerprint mismatch")
        return self

    def scientific_payload(self) -> dict[str, Any]:
        return {
            "research_question": self.research_question,
            "hypothesis": self.hypothesis,
            "category": self.category,
            "strategy_id": self.strategy_id,
            "strategy_version": self.strategy_version,
            "universe": self.universe,
            "period_start": self.period_start,
            "period_end": self.period_end,
            "dataset_reference": self.dataset_reference,
            "dataset_fingerprint": self.dataset_fingerprint,
            "code_commit": self.code_commit,
            "config": self.config,
            "config_fingerprint": self.config_fingerprint,
            "primary_metric": self.primary_metric,
            "secondary_metrics": self.secondary_metrics,
            "success_criteria": self.success_criteria,
            "failure_criteria": self.failure_criteria,
            "protocol_version": self.protocol_version,
            "master_seed": self.master_seed,
            "evidence_class": self.evidence_class,
            "evidence_marker": self.evidence_marker,
        }


class ResearchTrialResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    trial_id: str
    trial_fingerprint: str = Field(min_length=64, max_length=64)
    completed_at: datetime
    primary_metric_name: str
    primary_metric_value: Any
    secondary_metrics: dict[str, Any] = Field(default_factory=dict)
    result_fingerprint: str = Field(min_length=64, max_length=64)
    artifact_references: tuple[str, ...] = ()
    integrity_status: IntegrityStatus = IntegrityStatus.VERIFIED

    @field_validator("completed_at")
    @classmethod
    def normalize_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("result timestamp must be timezone-aware")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def portable_metrics(self) -> "ResearchTrialResult":
        validate_portable_value(self.primary_metric_value, path="primary_metric_value")
        validate_portable_value(self.secondary_metrics, path="secondary_metrics")
        return self

    def fingerprint_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="python", exclude={"result_fingerprint"})


class TrialEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    sequence: int = Field(ge=1)
    trial_id: str
    event_type: str
    occurred_at: datetime
    from_status: TrialStatus | None = None
    to_status: TrialStatus
    details: dict[str, Any] = Field(default_factory=dict)
    previous_event_hash: str | None = None
    event_hash: str = Field(min_length=64, max_length=64)

    @field_validator("occurred_at")
    @classmethod
    def event_time_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("event timestamp must be timezone-aware")
        return value.astimezone(UTC)

    def hash_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="python", exclude={"event_hash"})


class VerificationReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    trial_id: str
    valid: bool
    status: TrialStatus | None = None
    event_count: int = Field(ge=0)
    trial_fingerprint: str | None = None
    result_fingerprint: str | None = None
    issues: tuple[str, ...] = ()


class EnvironmentVerification(BaseModel):
    model_config = ConfigDict(frozen=True)

    trial_id: str
    reproducible: bool
    expected_commit: str
    current_commit: str | None = None
    current_working_tree_state: WorkingTreeState | None = None
    issues: tuple[str, ...] = ()
