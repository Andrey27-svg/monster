from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, allow_inf_nan=False)


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("integrity timestamps must be timezone-aware")
    return value.astimezone(UTC)


class ForwardTrialEventType(StrEnum):
    CANDIDATE_CREATED = "CANDIDATE_CREATED"
    ELIGIBILITY_CHECKED = "ELIGIBILITY_CHECKED"
    ENROLLED = "ENROLLED"
    ENTRY_ATTEMPTED = "ENTRY_ATTEMPTED"
    ENTRY_FILLED = "ENTRY_FILLED"
    ENTRY_REJECTED = "ENTRY_REJECTED"
    POSITION_OPENED = "POSITION_OPENED"
    PARTIAL_EXIT = "PARTIAL_EXIT"
    EXIT_FILLED = "EXIT_FILLED"
    TRADE_COMPLETED = "TRADE_COMPLETED"
    AUTOPSY_STARTED = "AUTOPSY_STARTED"
    AUTOPSY_COMPLETED = "AUTOPSY_COMPLETED"
    INVALIDATED = "INVALIDATED"
    CORRECTED = "CORRECTED"


class IntegrityStatus(StrEnum):
    CONSISTENT = "CONSISTENT"
    UNINITIALIZED = "UNINITIALIZED"
    INTEGRITY_ERROR_N_REGRESSION = "INTEGRITY_ERROR_N_REGRESSION"
    INTEGRITY_ERROR_LEDGER_SEQUENCE = "INTEGRITY_ERROR_LEDGER_SEQUENCE"
    INTEGRITY_ERROR_RESULT_LEDGER_MISMATCH = "INTEGRITY_ERROR_RESULT_LEDGER_MISMATCH"
    STALE_CACHED_N_REJECTED = "STALE_CACHED_N_REJECTED"


class ForwardTrialEvent(FrozenModel):
    event_id: str
    experiment_id: str
    enrollment_id: str | None = None
    trade_id: str | None = None
    event_type: ForwardTrialEventType
    event_time: datetime
    recorded_at: datetime
    sequence: int = Field(gt=0)
    source: str
    reason: str | None = None
    fingerprint: str

    _times = field_validator("event_time", "recorded_at")(_utc)


class ForwardNCheckpoint(FrozenModel):
    checkpoint_id: str
    experiment_id: str
    authoritative_n: int = Field(ge=0)
    ledger_last_sequence: int = Field(ge=0)
    ledger_fingerprint: str
    recorded_at: datetime
    reason: str
    fingerprint: str

    _recorded = field_validator("recorded_at")(_utc)


class ForwardIntegritySnapshot(FrozenModel):
    experiment_id: str
    status: IntegrityStatus
    research_fail_closed: bool
    authoritative_n: int = Field(ge=0)
    computed_from: str
    ledger_last_sequence: int = Field(ge=0)
    ledger_fingerprint: str
    last_confirmed_n: int | None = Field(default=None, ge=0)
    current_n: int = Field(ge=0)
    delta: int | None = None
    reason: str | None = None
    detected_at: datetime
    duplicate_completed_events: int = Field(ge=0)
    invalidated_events: int = Field(ge=0)

    _detected = field_validator("detected_at")(_utc)


class CoverageFormula(FrozenModel):
    metric_name: str
    numerator: int | float
    denominator: int | float
    value_percent: float | None
    formula: str
    numerator_meaning: str
    denominator_meaning: str
    included_states: tuple[str, ...] = ()
    excluded_states: tuple[str, ...] = ()
    time_window: str
    scope: str
    unit: str = "percent"
    caveat: str


class RuntimeOperationalState(StrEnum):
    PROCESS_DOWN = "PROCESS_DOWN"
    PROCESS_ALIVE_MARKET_BLIND = "PROCESS_ALIVE_MARKET_BLIND"
    PROCESS_ALIVE_ANALYTICS_STALE = "PROCESS_ALIVE_ANALYTICS_STALE"
    PROCESS_ALIVE_FINANCIAL_BLOCKED = "PROCESS_ALIVE_FINANCIAL_BLOCKED"
    OPERATIONAL = "OPERATIONAL"


class RuntimeHealthSummary(FrozenModel):
    state: RuntimeOperationalState
    process_up: bool
    market_connected: bool
    market_fresh: bool
    analytics_fresh: bool
    decision_active: bool
    financial_ready: bool
    reasons: tuple[str, ...] = ()
