from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class MetricAvailability(StrEnum):
    AVAILABLE = "AVAILABLE"
    NOT_AVAILABLE = "NOT_AVAILABLE"


class PipelineVerdict(StrEnum):
    PIPELINE_ACTIVE = "PIPELINE_ACTIVE"
    PIPELINE_IDLE_EXPECTED = "PIPELINE_IDLE_EXPECTED"
    PIPELINE_STALLED = "PIPELINE_STALLED"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    DEGRADED = "DEGRADED"


class StageMetric(FrozenModel):
    value: int | None = Field(default=None, ge=0)
    availability: MetricAvailability
    source: str


class RejectionReasonMetric(FrozenModel):
    reason_code: str
    count: int = Field(ge=0)
    percentage_of_evaluations: float = Field(ge=0)


class SymbolRejections(FrozenModel):
    symbol: str
    evaluated: int = Field(ge=0)
    reasons: tuple[RejectionReasonMetric, ...] = ()


class FunnelWindow(FrozenModel):
    name: str
    start_at: datetime | None
    end_at: datetime
    market_evaluations: StageMetric
    scanner_evaluations: StageMetric
    scanner_interesting: StageMetric
    decision_evaluations: StageMetric
    near_misses: StageMetric
    open_long_candidates: StageMetric
    risk_evaluated: StageMetric
    risk_approved: StageMetric
    risk_reduced: StageMetric
    risk_rejected: StageMetric
    paper_order_attempts: StageMetric
    paper_opened: StageMetric
    forward_eligible: StageMetric
    forward_enrolled: StageMetric
    completed: StageMetric
    top_rejection_reasons: tuple[RejectionReasonMetric, ...] = ()
    rejection_reasons_by_symbol: tuple[SymbolRejections, ...] = ()

    @field_validator("start_at", "end_at")
    @classmethod
    def normalize_time(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("funnel timestamps must be timezone-aware")
        return value.astimezone(UTC)


class FunnelDecisionEvent(FrozenModel):
    timestamp: datetime
    symbol: str
    action: str
    confidence: Decimal = Field(ge=0, le=1)
    reason_codes: tuple[str, ...] = ()
    risk_status: str | None = None
    execution_status: str
    paper_transaction_id: str | None = None
    outcome_at: datetime | None = None

    @field_validator("timestamp", "outcome_at")
    @classmethod
    def normalize_event_time(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("event timestamps must be timezone-aware")
        return value.astimezone(UTC)


class FunnelSnapshot(FrozenModel):
    generated_at: datetime
    experiment_id: str | None
    experiment_state: str | None
    account_id: str | None
    experiment_completed_trades: int | None = Field(default=None, ge=0)
    selected_window: str
    windows: dict[str, FunnelWindow]
    last_market_evaluation_at: datetime | None = None
    last_scanner_evaluation_at: datetime | None = None
    last_decision_evaluation_at: datetime | None = None
    last_risk_evaluation_at: datetime | None = None
    last_candidate_at: datetime | None = None
    last_paper_open_at: datetime | None = None
    last_forward_enrollment_at: datetime | None = None
    last_completed_forward_trade_at: datetime | None = None
    diagnostics_available: bool = True
    warnings: tuple[str, ...] = ()


class WatchdogInput(FrozenModel):
    now: datetime
    runtime_state: str | None
    runtime_started_at: datetime | None
    database_healthy: bool | None
    market_connected: bool | None
    candles_fresh: bool | None
    features_fresh: bool | None
    scanner_available: bool | None
    decision_component_wired: bool | None
    risk_reachable: bool | None
    forward_enrollment_available: bool | None
    blocking_warnings: tuple[str, ...] = ()
    decision_stall_seconds: float = Field(default=300.0, gt=0)
    startup_grace_seconds: float = Field(default=300.0, ge=0)
    decision_component_running: bool | None = None


class WatchdogSnapshot(FrozenModel):
    generated_at: datetime
    experiment_state: str | None
    completed_trades: int | None
    runtime: str
    database: str
    market: str
    candles: str
    features: str
    scanner: str
    decision_engine: str
    risk_engine: str
    forward_enrollment: str
    verdict: PipelineVerdict
    explanation: str
    diagnosis_code: str
    last_decision_evaluation_at: datetime | None = None
    last_candidate_at: datetime | None = None
    blocking_warnings: tuple[str, ...] = ()
    diagnostics_warnings: tuple[str, ...] = ()
