from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from monster.features.models import FeatureSnapshot
from monster.intelligence.models import ExternalEvent, HistoricalMode
from monster.market.models import Candle, Symbol
from monster.market.venue import CrossExchangeSnapshot
from monster.paper.models import PaperFill, PositionState
from monster.regime.models import RegimeShockObservation


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, allow_inf_nan=False)


class AnalysisMode(StrEnum):
    LIVE_KNOWLEDGE = "LIVE_KNOWLEDGE"
    RETROSPECTIVE_RESEARCH = "RETROSPECTIVE_RESEARCH"
    MARKET_ONLY = "MARKET_ONLY"

    @property
    def historical_mode(self) -> HistoricalMode | None:
        if self is AnalysisMode.LIVE_KNOWLEDGE:
            return HistoricalMode.MONSTER_KNOWN_AT_TIME
        if self is AnalysisMode.RETROSPECTIVE_RESEARCH:
            return HistoricalMode.HISTORICAL_RESEARCH
        return None


class TimelinePhase(StrEnum):
    PRE_ENTRY = "PRE_ENTRY"
    ENTRY = "ENTRY"
    EARLY_TRADE = "EARLY_TRADE"
    MID_TRADE = "MID_TRADE"
    PRE_EXIT = "PRE_EXIT"
    EXIT = "EXIT"
    POST_EXIT = "POST_EXIT"


class LeadLagRelation(StrEnum):
    PRECEDES = "PRECEDES"
    COINCIDES = "COINCIDES"
    FOLLOWS = "FOLLOWS"
    UNKNOWN = "UNKNOWN"


class EvidenceStrength(StrEnum):
    INSUFFICIENT = "INSUFFICIENT"
    VERY_WEAK = "VERY_WEAK"
    WEAK = "WEAK"
    MODERATE = "MODERATE"
    STRONG = "STRONG"
    VERY_STRONG = "VERY_STRONG"


class HypothesisStatus(StrEnum):
    SUPPORTED = "SUPPORTED"
    COMPETING = "COMPETING"
    CONTRADICTED = "CONTRADICTED"
    UNRESOLVED = "UNRESOLVED"


class HypothesisType(StrEnum):
    SYSTEMIC_MARKET_MOVE = "SYSTEMIC_MARKET_MOVE"
    ASSET_SPECIFIC_EVENT = "ASSET_SPECIFIC_EVENT"
    EXCHANGE_SPECIFIC_EVENT = "EXCHANGE_SPECIFIC_EVENT"
    LIQUIDITY_EVENT = "LIQUIDITY_EVENT"
    VOLATILITY_EXPANSION = "VOLATILITY_EXPANSION"
    LATE_ENTRY = "LATE_ENTRY"
    FALSE_BREAKOUT = "FALSE_BREAKOUT"
    TREND_REVERSAL = "TREND_REVERSAL"
    REGIME_TRANSITION = "REGIME_TRANSITION"
    SHOCK_NOT_DETECTED_EARLY_ENOUGH = "SHOCK_NOT_DETECTED_EARLY_ENOUGH"
    CROSS_EXCHANGE_DISAGREEMENT = "CROSS_EXCHANGE_DISAGREEMENT"
    EXECUTION_COST_DAMAGE = "EXECUTION_COST_DAMAGE"
    STOP_PLACEMENT_EFFECT = "STOP_PLACEMENT_EFFECT"
    NORMAL_STATISTICAL_LOSS = "NORMAL_STATISTICAL_LOSS"
    NORMAL_STATISTICAL_WIN = "NORMAL_STATISTICAL_WIN"
    PROFIT_FROM_UNEXPECTED_EXTERNAL_EVENT = "PROFIT_FROM_UNEXPECTED_EXTERNAL_EVENT"
    LOSS_FROM_UNEXPECTED_EXTERNAL_EVENT = "LOSS_FROM_UNEXPECTED_EXTERNAL_EVENT"
    PROCESS_ERROR = "PROCESS_ERROR"
    DATA_QUALITY_ISSUE = "DATA_QUALITY_ISSUE"
    UNKNOWN = "UNKNOWN"


class ProcessQuality(StrEnum):
    GOOD = "GOOD"
    BAD = "BAD"
    UNCERTAIN = "UNCERTAIN"
    UNKNOWN = "UNKNOWN"


class OutcomeQuality(StrEnum):
    WIN = "WIN"
    LOSS = "LOSS"
    FLAT = "FLAT"
    UNKNOWN = "UNKNOWN"


class ProcessOutcomeClass(StrEnum):
    GOOD_PROCESS_GOOD_OUTCOME = "GOOD_PROCESS_GOOD_OUTCOME"
    GOOD_PROCESS_BAD_OUTCOME = "GOOD_PROCESS_BAD_OUTCOME"
    BAD_PROCESS_GOOD_OUTCOME = "BAD_PROCESS_GOOD_OUTCOME"
    BAD_PROCESS_BAD_OUTCOME = "BAD_PROCESS_BAD_OUTCOME"
    UNRESOLVED = "UNRESOLVED"


class PrimaryAttribution(StrEnum):
    SYSTEMIC_MARKET_MOVE = "SYSTEMIC_MARKET_MOVE"
    ASSET_SPECIFIC_EVENT = "ASSET_SPECIFIC_EVENT"
    EXCHANGE_SPECIFIC_EVENT = "EXCHANGE_SPECIFIC_EVENT"
    EXECUTION_COST_DAMAGE = "EXECUTION_COST_DAMAGE"
    LATE_ENTRY = "LATE_ENTRY"
    FALSE_BREAKOUT = "FALSE_BREAKOUT"
    REGIME_TRANSITION = "REGIME_TRANSITION"
    NORMAL_STATISTICAL_LOSS = "NORMAL_STATISTICAL_LOSS"
    NORMAL_STATISTICAL_WIN = "NORMAL_STATISTICAL_WIN"
    DATA_QUALITY_ISSUE = "DATA_QUALITY_ISSUE"
    MULTIFACTOR_UNRESOLVED = "MULTIFACTOR_UNRESOLVED"
    UNKNOWN = "UNKNOWN"


class ExperienceCategory(StrEnum):
    SYSTEMIC_MOVE_NOT_DETECTED = "SYSTEMIC_MOVE_NOT_DETECTED"
    SYSTEMIC_MOVE_AFTER_ENTRY = "SYSTEMIC_MOVE_AFTER_ENTRY"
    LATE_ENTRY = "LATE_ENTRY"
    FALSE_BREAKOUT = "FALSE_BREAKOUT"
    COSTS_TOO_LARGE = "COSTS_TOO_LARGE"
    ASSET_SPECIFIC_EVENT = "ASSET_SPECIFIC_EVENT"
    EXCHANGE_SPECIFIC_EVENT = "EXCHANGE_SPECIFIC_EVENT"
    LIQUIDITY_PROBLEM = "LIQUIDITY_PROBLEM"
    REGIME_TRANSITION = "REGIME_TRANSITION"
    SHOCK_EVENT = "SHOCK_EVENT"
    NORMAL_STATISTICAL_LOSS = "NORMAL_STATISTICAL_LOSS"
    NORMAL_STATISTICAL_WIN = "NORMAL_STATISTICAL_WIN"
    LUCKY_WIN_EXTERNAL_EVENT = "LUCKY_WIN_EXTERNAL_EVENT"
    UNLUCKY_LOSS_EXTERNAL_EVENT = "UNLUCKY_LOSS_EXTERNAL_EVENT"
    PROCESS_ERROR = "PROCESS_ERROR"
    DATA_QUALITY_LIMITATION = "DATA_QUALITY_LIMITATION"
    UNKNOWN = "UNKNOWN"


class AutopsyState(StrEnum):
    COMPLETE = "COMPLETE"
    DEGRADED = "DEGRADED"
    STALE_EVIDENCE = "STALE_EVIDENCE"


class QualityLevel(StrEnum):
    GOOD = "GOOD"
    PARTIAL = "PARTIAL"
    INSUFFICIENT = "INSUFFICIENT"
    UNAVAILABLE = "UNAVAILABLE"


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("autopsy timestamps must be timezone-aware")
    return value.astimezone(UTC)


class TradeRecord(FrozenModel):
    trade_id: str
    account_id: str
    position: PositionState
    fills: tuple[PaperFill, ...]
    entry_time: datetime
    exit_time: datetime
    entry_price: Decimal = Field(gt=0)
    exit_price: Decimal = Field(gt=0)
    gross_pnl_rub: Decimal
    fees_rub: Decimal = Field(ge=0)
    net_pnl_rub: Decimal
    exit_reason: str
    fingerprint: str = Field(min_length=64, max_length=64)

    _times = field_validator("entry_time", "exit_time")(_utc)

    @model_validator(mode="after")
    def completed(self) -> "TradeRecord":
        if self.exit_time <= self.entry_time:
            raise ValueError("trade must be completed after entry")
        if any(item.account_id != self.account_id for item in self.fills):
            raise ValueError("fill account mismatch")
        return self

    @property
    def symbol(self) -> Symbol:
        return self.position.symbol

    @property
    def duration(self) -> timedelta:
        return self.exit_time - self.entry_time


class TradeThesisSnapshot(FrozenModel):
    decision_id: str | None = None
    thesis_id: str | None = None
    decision_reason_codes: tuple[str, ...] = ()
    scanner_score: float | None = None
    feature_snapshot: FeatureSnapshot | None = None
    risk_status: str | None = None
    stop_reference: Decimal | None = None
    partial_target: Decimal | None = None
    full_target: Decimal | None = None
    max_holding_seconds: int | None = None
    known_intelligence_event_ids: tuple[str, ...] = ()
    missing_fields: tuple[str, ...] = ()
    fingerprint: str


class TimelineWindow(FrozenModel):
    phase: TimelinePhase
    start_time: datetime
    end_time: datetime
    candle_count: int = Field(ge=0)
    symbol_return: float | None = None
    benchmark_return: float | None = None
    abnormal_return: float | None = None
    event_ids: tuple[str, ...] = ()
    diagnostic_only: bool = False

    _times = field_validator("start_time", "end_time")(_utc)


class TradeTimeline(FrozenModel):
    windows: tuple[TimelineWindow, ...]
    raw_entry_time: datetime
    raw_exit_time: datetime
    post_exit_end: datetime
    move_onset_time: datetime | None = None
    move_threshold: float | None = None
    fingerprint: str

    _times = field_validator("raw_entry_time", "raw_exit_time", "post_exit_end", "move_onset_time")(_utc)


class MarketPathMetrics(FrozenModel):
    asset_return: float | None
    benchmark_return: float | None
    abnormal_return: float | None
    btc_return: float | None
    eth_return: float | None
    breadth: float | None
    mae: float | None
    mfe: float | None
    post_exit_return: float | None
    post_exit_mae: float | None
    post_exit_mfe: float | None
    path_descriptor: str
    significant_move_threshold: float


class ExecutionCostAnalysis(FrozenModel):
    gross_pnl_rub: Decimal
    fees_rub: Decimal = Field(ge=0)
    spread_slippage_rub: Decimal = Field(ge=0)
    net_pnl_rub: Decimal
    costs_consumed_gross_edge: bool
    historical_orderbook_available: bool
    limitations: tuple[str, ...] = ()


class EventTiming(FrozenModel):
    event_id: str
    event_time: datetime | None
    publication_time: datetime | None
    observed_time: datetime
    relation_to_move: LeadLagRelation
    seconds_from_move: float | None
    known_at_entry: bool
    known_live: bool

    _times = field_validator("event_time", "publication_time", "observed_time")(_utc)


class ExternalEvidenceBundle(FrozenModel):
    mode: AnalysisMode
    snapshot_fingerprint: str | None = None
    event_ids: tuple[str, ...] = ()
    claim_ids: tuple[str, ...] = ()
    document_ids: tuple[str, ...] = ()
    event_timings: tuple[EventTiming, ...] = ()
    independent_confirmation_count: int = Field(default=0, ge=0)
    spread_count: int = Field(default=0, ge=0)
    coverage_complete: bool = False
    coverage_notes: tuple[str, ...] = ()
    event_reliability_metadata: dict[str, dict[str, Any]] = Field(default_factory=dict)
    untrusted_text_excluded: bool = True

    @model_validator(mode="after")
    def mode_boundary(self) -> "ExternalEvidenceBundle":
        if self.mode is AnalysisMode.MARKET_ONLY and (
            self.event_ids or self.claim_ids or self.document_ids
        ):
            raise ValueError("MARKET_ONLY cannot contain external evidence")
        return self


class EvidenceItem(FrozenModel):
    code: str
    description: str
    reference_ids: tuple[str, ...] = ()
    observed_value: str | None = None


class CausalHypothesis(FrozenModel):
    hypothesis_type: HypothesisType
    description: str
    evidence_for: tuple[EvidenceItem, ...]
    evidence_against: tuple[EvidenceItem, ...]
    missing_evidence: tuple[str, ...]
    temporal_consistency: LeadLagRelation
    market_consistency: str
    source_consistency: str
    strength: EvidenceStrength
    status: HypothesisStatus
    fingerprint: str


class AutopsyQuality(FrozenModel):
    market_data_quality: QualityLevel
    external_data_quality: QualityLevel
    timing_quality: QualityLevel
    source_quality: QualityLevel
    cross_exchange_quality: QualityLevel
    overall_evidence_quality: QualityLevel
    issues: tuple[str, ...] = ()


class TradeAutopsy(FrozenModel):
    autopsy_id: str
    logical_autopsy_id: str
    previous_revision_id: str | None = None
    revision: int = Field(default=1, ge=1)
    trade_id: str
    account_id: str
    symbol: Symbol
    entry_time: datetime
    exit_time: datetime
    analysis_started_at: datetime
    analysis_mode: AnalysisMode
    causal_protocol_version: str
    causal_protocol_fingerprint: str
    hypothesis_taxonomy_version: str
    experience_taxonomy_version: str
    code_version: str
    schema_revision: str
    market_data_fingerprint: str
    intelligence_snapshot_fingerprint: str | None
    trade_fingerprint: str
    exit_reason: str
    thesis: TradeThesisSnapshot
    timeline: TradeTimeline
    market_path: MarketPathMetrics
    execution_costs: ExecutionCostAnalysis
    external_evidence: ExternalEvidenceBundle
    hypotheses: tuple[CausalHypothesis, ...]
    primary_attribution: PrimaryAttribution
    secondary_attributions: tuple[HypothesisType, ...]
    process_quality: ProcessQuality
    outcome_quality: OutcomeQuality
    process_outcome_class: ProcessOutcomeClass
    quality: AutopsyQuality
    uncertainties: tuple[str, ...]
    human_report: str
    state: AutopsyState
    result_version: str
    config_fingerprint: str
    result_fingerprint: str
    evidence_fingerprint: str | None = None

    _times = field_validator("entry_time", "exit_time", "analysis_started_at")(_utc)


class ExperienceRecord(FrozenModel):
    experience_id: str
    autopsy_id: str
    trade_id: str
    symbol: Symbol
    outcome: OutcomeQuality
    process_quality: ProcessQuality
    primary_attribution: PrimaryAttribution
    secondary_attributions: tuple[HypothesisType, ...]
    labels: tuple[ExperienceCategory, ...]
    evidence_strength: EvidenceStrength
    market_regime_at_entry: str | None
    shock_at_entry: str | None
    entry_observations: tuple[str, ...]
    execution_observations: tuple[str, ...]
    information_observations: tuple[str, ...]
    known_at_entry: tuple[str, ...]
    post_entry_surprises: tuple[str, ...]
    uncertainties: tuple[str, ...]
    protocol_version: str
    taxonomy_version: str
    fingerprint: str


class ExperienceSummary(FrozenModel):
    sample_size: int = Field(ge=0)
    resolved: int = Field(ge=0)
    unknown: int = Field(ge=0)
    unknown_rate: float = Field(ge=0, le=1)
    category_counts: dict[str, int]
    process_quality_counts: dict[str, int]
    outcome_counts: dict[str, int]
    attribution_counts: dict[str, int]
    average_net_pnl_by_attribution: dict[str, Decimal]


class AutopsyInput(FrozenModel):
    trade: TradeRecord
    candles_by_symbol: dict[Symbol, tuple[Candle, ...]]
    thesis: TradeThesisSnapshot
    external_events: tuple[ExternalEvent, ...] = ()
    intelligence_snapshot_fingerprint: str | None = None
    external_coverage_complete: bool = False
    external_coverage_notes: tuple[str, ...] = ()
    regime_observations: tuple[RegimeShockObservation, ...] = ()
    cross_exchange: tuple[CrossExchangeSnapshot, ...] = ()
    unresolved_market_gaps: tuple[str, ...] = ()
    market_data_fingerprint: str
    analysis_mode: AnalysisMode
    analysis_started_at: datetime

    _analysis_utc = field_validator("analysis_started_at")(_utc)

    @model_validator(mode="after")
    def strict_mode(self) -> "AutopsyInput":
        if self.analysis_mode is AnalysisMode.MARKET_ONLY and self.external_events:
            raise ValueError("MARKET_ONLY input cannot contain external events")
        return self


class AutopsyEvidenceBundle(FrozenModel):
    autopsy_id: str
    thesis: TradeThesisSnapshot
    timeline: TradeTimeline
    market_evidence: MarketPathMetrics
    event_evidence: ExternalEvidenceBundle
    hypotheses: tuple[CausalHypothesis, ...]
    evidence_for: tuple[EvidenceItem, ...]
    evidence_against: tuple[EvidenceItem, ...]
    unknowns: tuple[str, ...]
    source_provenance_ids: tuple[str, ...]
    fingerprint: str
    unrestricted_database_access: bool = False
    unrestricted_web_access: bool = False


class AutopsyAuditEvent(FrozenModel):
    audit_id: str
    autopsy_id: str
    event_type: str
    occurred_at: datetime
    detail: dict[str, Any] = Field(default_factory=dict)
    fingerprint: str

    _time = field_validator("occurred_at")(_utc)
