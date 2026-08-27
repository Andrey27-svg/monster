from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, field_validator


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, allow_inf_nan=False)


class DecisionProcessQuality(StrEnum):
    GOOD_PROCESS = "GOOD_PROCESS"
    ACCEPTABLE_PROCESS = "ACCEPTABLE_PROCESS"
    WEAK_PROCESS = "WEAK_PROCESS"
    BAD_PROCESS = "BAD_PROCESS"
    UNKNOWN = "UNKNOWN"


class QualityReason(StrEnum):
    LATE_ENTRY = "LATE_ENTRY"
    CHASED_PUMP = "CHASED_PUMP"
    FALSE_BREAKOUT = "FALSE_BREAKOUT"
    WEAK_CONFIRMATION = "WEAK_CONFIRMATION"
    OVEREXTENDED_ENTRY = "OVEREXTENDED_ENTRY"
    REGIME_MISMATCH = "REGIME_MISMATCH"
    CROWDING_RISK = "CROWDING_RISK"
    INSUFFICIENT_REWARD_AFTER_COSTS = "INSUFFICIENT_REWARD_AFTER_COSTS"
    COSTS_DESTROYED_EDGE = "COSTS_DESTROYED_EDGE"
    DATA_QUALITY_LIMITATION = "DATA_QUALITY_LIMITATION"
    SCANNER_CONFIRMATIONS_NOT_FROZEN = "SCANNER_CONFIRMATIONS_NOT_FROZEN"
    ENTRY_MARKET_FRESHNESS_NOT_PROVEN = "ENTRY_MARKET_FRESHNESS_NOT_PROVEN"
    ENTRY_DATA_QUALITY_NOT_ACCEPTABLE = "ENTRY_DATA_QUALITY_NOT_ACCEPTABLE"
    MARKET_CONTEXT_NOT_FROZEN = "MARKET_CONTEXT_NOT_FROZEN"
    EXECUTION_ESTIMATE_NOT_FROZEN = "EXECUTION_ESTIMATE_NOT_FROZEN"
    DECISION_EVIDENCE_NOT_FROZEN = "DECISION_EVIDENCE_NOT_FROZEN"
    RISK_EVIDENCE_NOT_FROZEN = "RISK_EVIDENCE_NOT_FROZEN"
    SHOCK_EVENT = "SHOCK_EVENT"
    EXCHANGE_SPECIFIC_EVENT = "EXCHANGE_SPECIFIC_EVENT"
    NORMAL_STATISTICAL_LOSS = "NORMAL_STATISTICAL_LOSS"
    GOOD_SETUP_BAD_OUTCOME = "GOOD_SETUP_BAD_OUTCOME"
    BAD_SETUP_GOOD_OUTCOME = "BAD_SETUP_GOOD_OUTCOME"
    CORRECT_NO_TRADE = "CORRECT_NO_TRADE"
    MISSED_OPPORTUNITY = "MISSED_OPPORTUNITY"


class Outcome(StrEnum):
    WIN = "WIN"
    LOSS = "LOSS"
    FLAT = "FLAT"
    UNKNOWN = "UNKNOWN"


class EntryDecisionEvidence(FrozenModel):
    evidence_id: str
    enrollment_id: str
    trade_id: str
    as_of: datetime
    captured_at: datetime
    features_available: bool
    scanner_seen: bool | None
    scanner_score: Decimal | None
    momentum_confirmed: bool | None
    trend_confirmed: bool | None
    volume_confirmed: bool | None
    breakout_confirmed: bool | None
    market_fresh: bool
    data_quality: str
    baseline_decision: str | None
    decision_reasons: tuple[str, ...] = ()
    risk_status: str | None
    capacity_available: bool | None
    regime_state: str | None
    regime_compatible: bool | None
    shock_state: str | None
    pump_state: str | None
    entry_lateness_seconds: int | None
    overextension_fraction: Decimal | None
    expected_edge_after_costs_rub: Decimal | None
    estimated_costs_rub: Decimal | None
    market_context_available: bool
    execution_estimate_available: bool
    source_fingerprint: str

    @field_validator("as_of", "captured_at")
    @classmethod
    def utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("decision evidence timestamps must be timezone-aware")
        return value.astimezone(UTC)


class ProcessOutcomeCell(StrEnum):
    GOOD_PROCESS_WIN = "GOOD_PROCESS+WIN"
    GOOD_PROCESS_LOSS = "GOOD_PROCESS+LOSS"
    GOOD_PROCESS_FLAT = "GOOD_PROCESS+FLAT"
    ACCEPTABLE_PROCESS_WIN = "ACCEPTABLE_PROCESS+WIN"
    ACCEPTABLE_PROCESS_LOSS = "ACCEPTABLE_PROCESS+LOSS"
    ACCEPTABLE_PROCESS_FLAT = "ACCEPTABLE_PROCESS+FLAT"
    WEAK_PROCESS_WIN = "WEAK_PROCESS+WIN"
    WEAK_PROCESS_LOSS = "WEAK_PROCESS+LOSS"
    WEAK_PROCESS_FLAT = "WEAK_PROCESS+FLAT"
    BAD_PROCESS_WIN = "BAD_PROCESS+WIN"
    BAD_PROCESS_LOSS = "BAD_PROCESS+LOSS"
    BAD_PROCESS_FLAT = "BAD_PROCESS+FLAT"
    UNRESOLVED = "UNRESOLVED"


class DecisionQualityAssessment(FrozenModel):
    assessment_id: str
    classifier_version: str
    enrollment_id: str
    trade_id: str
    assessed_at: datetime
    evidence_as_of: datetime
    process_quality: DecisionProcessQuality
    process_reasons: tuple[QualityReason, ...]
    process_input_fingerprint: str
    outcome: Outcome
    outcome_reasons: tuple[QualityReason, ...] = ()
    outcome_fingerprint: str
    process_outcome_matrix: ProcessOutcomeCell
    diagnostic_only: bool = True
    fingerprint: str

    @field_validator("assessed_at", "evidence_as_of")
    @classmethod
    def utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("assessment timestamps must be timezone-aware")
        return value.astimezone(UTC)
