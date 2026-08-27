from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from monster.market.models import Symbol


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, allow_inf_nan=False)


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("forward timestamps must be timezone-aware")
    return value.astimezone(UTC)


class ExperimentState(StrEnum):
    DRAFT = "DRAFT"
    SEALED = "SEALED"
    COLLECTING = "COLLECTING"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    INVALIDATED = "INVALIDATED"


class CandidateOrigin(StrEnum):
    LIVE_RUNTIME = "LIVE_RUNTIME"
    REPLAY = "REPLAY"
    SYNTHETIC_TEST = "SYNTHETIC_TEST"
    MANUAL_TEST = "MANUAL_TEST"


class ExclusionReason(StrEnum):
    REJECTED_NOT_FORWARD = "REJECTED_NOT_FORWARD"
    SYNTHETIC_TEST = "SYNTHETIC_TEST"
    REPLAY_TRADE = "REPLAY_TRADE"
    DATA_CORRUPTION = "DATA_CORRUPTION"
    DUPLICATE_IDENTITY = "DUPLICATE_IDENTITY"
    INVALID_FINANCIAL_STATE = "INVALID_FINANCIAL_STATE"
    EXPERIMENT_NOT_SEALED = "EXPERIMENT_NOT_SEALED"
    CONFIG_MISMATCH = "CONFIG_MISMATCH"
    MANUAL_TEST_ACCOUNT = "MANUAL_TEST_ACCOUNT"
    CRITICAL_ENTRY_EVIDENCE_FAILURE = "CRITICAL_ENTRY_EVIDENCE_FAILURE"


class EnrollmentStatus(StrEnum):
    EXCLUDED = "EXCLUDED"
    OPEN = "OPEN"
    READY_FOR_AUTOPSY = "READY_FOR_AUTOPSY"
    AUTOPSY_PENDING = "AUTOPSY_PENDING"
    AUTOPSY_FAILED = "AUTOPSY_FAILED"
    AUTOPSY_COMPLETE = "AUTOPSY_COMPLETE"
    INVALIDATED = "INVALIDATED"


class AuditEventType(StrEnum):
    EXPERIMENT_CREATED = "EXPERIMENT_CREATED"
    EXPERIMENT_SEALED = "EXPERIMENT_SEALED"
    COLLECTION_STARTED = "COLLECTION_STARTED"
    TRADE_CANDIDATE_SEEN = "TRADE_CANDIDATE_SEEN"
    TRADE_ENROLLED = "TRADE_ENROLLED"
    TRADE_EXCLUDED = "TRADE_EXCLUDED"
    ENTRY_SNAPSHOT_PERSISTED = "ENTRY_SNAPSHOT_PERSISTED"
    TRADE_CLOSED = "TRADE_CLOSED"
    AUTOPSY_SCHEDULED = "AUTOPSY_SCHEDULED"
    AUTOPSY_FAILED = "AUTOPSY_FAILED"
    AUTOPSY_COMPLETED = "AUTOPSY_COMPLETED"
    EXPERIENCE_APPENDED = "EXPERIENCE_APPENDED"
    MILESTONE_REACHED = "MILESTONE_REACHED"
    CONFIG_MISMATCH = "CONFIG_MISMATCH"
    EXPERIMENT_PAUSED = "EXPERIMENT_PAUSED"
    EXPERIMENT_RESUMED = "EXPERIMENT_RESUMED"
    EXPERIMENT_INVALIDATED = "EXPERIMENT_INVALIDATED"
    EXPERIMENT_COMPLETED = "EXPERIMENT_COMPLETED"
    RUNTIME_LIVE_STARTED = "RUNTIME_LIVE_STARTED"
    RUNTIME_OFFLINE_STARTED = "RUNTIME_OFFLINE_STARTED"


class HypothesisOutcome(StrEnum):
    SUPPORTS = "SUPPORTS"
    DOES_NOT_SUPPORT = "DOES_NOT_SUPPORT"
    MIXED = "MIXED"
    INSUFFICIENT_SAMPLE = "INSUFFICIENT_SAMPLE"


class FrozenComponents(FrozenModel):
    baseline_version: str
    baseline_fingerprint: str
    feature_version: str
    feature_fingerprint: str
    scanner_version: str
    scanner_fingerprint: str
    decision_version: str
    decision_fingerprint: str
    risk_version: str
    risk_fingerprint: str
    execution_version: str
    execution_fingerprint: str
    regime_version: str
    regime_fingerprint: str
    shock_version: str
    shock_fingerprint: str
    causal_protocol_version: str
    causal_protocol_fingerprint: str
    experience_taxonomy_version: str
    experience_taxonomy_fingerprint: str
    diagnostic_fingerprint: str
    intelligence_processing_version: str
    intelligence_processing_fingerprint: str
    source_registry_fingerprint: str


class ForwardHypothesis(FrozenModel):
    hypothesis_id: str
    statement: str
    registered_at: datetime
    version: str
    fingerprint: str

    _registered_utc = field_validator("registered_at")(_utc)


class ForwardExperiment(FrozenModel):
    experiment_revision_id: str
    experiment_id: str
    previous_revision_id: str | None = None
    revision: int = Field(ge=1)
    name: str
    created_at: datetime
    sealed_at: datetime | None = None
    state: ExperimentState
    account_id: str
    universe: tuple[Symbol, ...]
    venues: tuple[str, ...]
    cohort_id: str
    coverage_cohort_id: str
    frozen: FrozenComponents
    inclusion_rules_version: str
    exclusion_rules_version: str
    evaluation_protocol_version: str
    code_version: str
    schema_version: str
    config_fingerprint: str
    hypotheses: tuple[ForwardHypothesis, ...]
    fingerprint: str

    _times = field_validator("created_at", "sealed_at")(_utc)


class SourceCoverageItem(FrozenModel):
    source_id: str
    state: str
    checked_at: datetime | None = None
    last_successful_poll: datetime | None = None

    _times = field_validator("checked_at", "last_successful_poll")(_utc)


class ForwardEntrySnapshot(FrozenModel):
    snapshot_id: str
    as_of: datetime
    captured_at: datetime
    recovered_after_entry: bool = False
    symbol: Symbol
    entry_price: Decimal = Field(gt=0)
    feature_snapshot: dict[str, Any]
    scanner_snapshot: dict[str, Any]
    decision_id: str
    decision_version: str
    decision_input_fingerprint: str
    decision_reasons: tuple[str, ...]
    risk_decision_id: str
    risk_version: str
    risk_status: str
    approved_notional_rub: Decimal = Field(ge=0)
    regime_state: str | None = None
    shock_state: str | None = None
    regime_observation_fingerprint: str | None = None
    cross_exchange_fingerprint: str | None = None
    cross_exchange_state: str | None = None
    intelligence_snapshot_fingerprint: str | None = None
    known_event_ids: tuple[str, ...] = ()
    relevant_event_ids: tuple[str, ...] = ()
    known_claim_ids: tuple[str, ...] = ()
    source_coverage: tuple[SourceCoverageItem, ...] = ()
    source_coverage_state: str = "UNAVAILABLE"
    data_quality: dict[str, Any] = Field(default_factory=dict)
    runtime_state: str
    component_fingerprints: dict[str, str]
    fingerprint: str

    _times = field_validator("as_of", "captured_at")(_utc)


class ForwardTradeCandidate(FrozenModel):
    candidate_id: str
    account_id: str
    trade_id: str
    thesis_id: str | None
    intent_id: str | None
    command_id: str
    transaction_id: str
    symbol: Symbol
    entry_time: datetime
    origin: CandidateOrigin
    execution_data_source: str
    decision_version: str | None = None
    decision_execution_status: str | None = None
    risk_status: str | None = None
    risk_reservation_status: str | None = None
    observed_at: datetime
    fingerprint: str

    _times = field_validator("entry_time", "observed_at")(_utc)


class ForwardTradeEnrollment(FrozenModel):
    enrollment_id: str
    experiment_id: str
    experiment_revision_id: str
    cohort_id: str
    candidate_id: str
    trade_id: str
    thesis_id: str | None
    intent_id: str | None
    account_id: str
    symbol: Symbol
    entry_time: datetime
    enrolled_at: datetime
    eligible: bool
    exclusion_reason: ExclusionReason | None = None
    entry_snapshot: ForwardEntrySnapshot | None = None
    status: EnrollmentStatus
    fingerprint: str

    _times = field_validator("entry_time", "enrolled_at")(_utc)


class ForwardTradeResult(FrozenModel):
    result_id: str
    enrollment_id: str
    experiment_id: str
    trade_id: str
    exit_time: datetime
    exit_reason: str
    fill_transaction_ids: tuple[str, ...]
    gross_pnl_rub: Decimal
    fees_rub: Decimal = Field(ge=0)
    net_pnl_rub: Decimal
    holding_seconds: int = Field(ge=0)
    initial_notional_rub: Decimal = Field(ge=0)
    turnover_rub: Decimal = Field(ge=0)
    financial_fingerprint: str
    position_fingerprint: str
    created_at: datetime
    fingerprint: str

    _times = field_validator("exit_time", "created_at")(_utc)


class ForwardAutopsyLink(FrozenModel):
    link_id: str
    enrollment_id: str
    trade_id: str
    state: EnrollmentStatus
    analysis_mode: str
    autopsy_id: str | None = None
    experience_id: str | None = None
    error_type: str | None = None
    attempt: int = Field(ge=1)
    created_at: datetime
    fingerprint: str

    _created_utc = field_validator("created_at")(_utc)


class ForwardMilestone(FrozenModel):
    milestone_id: str
    experiment_id: str
    completed_trades: int = Field(gt=0)
    reached_at: datetime
    report_fingerprint: str
    fingerprint: str

    _reached_utc = field_validator("reached_at")(_utc)


class ForwardAuditEvent(FrozenModel):
    audit_id: str
    experiment_id: str
    event_type: AuditEventType
    occurred_at: datetime
    object_id: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)
    fingerprint: str

    _occurred_utc = field_validator("occurred_at")(_utc)


class ForwardReport(FrozenModel):
    experiment_id: str
    state: ExperimentState
    as_of: datetime
    interim: bool = True
    sample_warning: str
    candidates: int
    eligible: int
    enrolled: int
    excluded: int
    exclusion_reason_counts: dict[str, int]
    open_trades: int
    completed_trades: int
    result_rows: int | None = None
    autopsied_trades: int
    autopsy_pending: int
    autopsy_failed: int
    invalidated: int
    wins: int
    losses: int
    flats: int
    net_pnl_rub: Decimal
    gross_pnl_rub: Decimal
    fees_rub: Decimal
    return_fraction: Decimal | None = None
    return_percent: Decimal | None = None
    # Backward-compatible alias.  This value is a fraction, despite the old name.
    return_pct: Decimal | None
    net_expectancy_after_fees_rub: Decimal | None
    gross_expectancy_rub: Decimal | None
    profit_factor: Decimal | None
    win_rate: Decimal | None
    average_win_rub: Decimal | None
    average_loss_rub: Decimal | None
    max_drawdown_pct: Decimal | None
    max_drawdown_fraction: Decimal | None = None
    max_drawdown_percent: Decimal | None = None
    turnover_rub: Decimal
    exposure_seconds: int
    exposure_ratio: Decimal | None
    process_quality_counts: dict[str, int]
    process_quality_rates: dict[str, Decimal]
    outcome_counts: dict[str, int]
    outcome_rates: dict[str, Decimal]
    experience_counts: dict[str, int]
    experience_rates: dict[str, Decimal]
    process_outcome_matrix: dict[str, int]
    external_coverage_counts: dict[str, int]
    external_coverage_rates: dict[str, Decimal]
    relevant_live_events: int
    backfilled_only_relevant_information: int
    no_relevant_event_under_healthy_coverage: int
    insufficient_external_coverage: int
    runtime_wall_seconds: int
    runtime_live_seconds: int
    runtime_offline_seconds: int
    runtime_degraded_seconds: int
    benchmark_returns: dict[str, Decimal | None]
    milestones_reached: tuple[int, ...]
    hypothesis_outcomes: dict[str, HypothesisOutcome]
    coverage_limitations: tuple[str, ...]
    authoritative_n: int | None = None
    authoritative_n_computed_from: str | None = None
    ledger_last_sequence: int | None = None
    ledger_fingerprint: str | None = None
    integrity_status: str = "UNINITIALIZED"
    fingerprint: str

    _as_of_utc = field_validator("as_of")(_utc)


class ForwardEvidenceItem(FrozenModel):
    enrollment: ForwardTradeEnrollment
    result: ForwardTradeResult | None
    autopsy_link: ForwardAutopsyLink | None
    current_status: EnrollmentStatus


class ForwardEvidenceDataset(FrozenModel):
    version: str
    experiment_id: str
    generated_at: datetime
    items: tuple[ForwardEvidenceItem, ...]
    fingerprint: str

    _generated_utc = field_validator("generated_at")(_utc)
