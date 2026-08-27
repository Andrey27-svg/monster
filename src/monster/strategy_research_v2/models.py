from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from monster.common.fingerprint import fingerprint
from monster.derivatives.models import BasisState, DerivativesMarketState, FundingState, OIState
from monster.market.models import Symbol
from monster.market_context.models import (
    AlignmentState,
    LeadershipState,
    MomentumState,
    ProvenanceMode,
    RelativeStrengthState,
    StablecoinState,
    TrendState,
    VolatilityState,
)
from monster.replay.models import ExecutionAssumptions
from monster.strategy_research.models import SharedExitConfig


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True)


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("strategy-research-v2 timestamps must be timezone-aware")
    return value.astimezone(UTC)


class V2StrategyFamily(StrEnum):
    LEVERAGE_BUILDUP_CONTINUATION = "LEVERAGE_BUILDUP_CONTINUATION"
    CROWDING_AVOIDANCE = "CROWDING_AVOIDANCE"
    DELEVERAGING_RECOVERY = "DELEVERAGING_RECOVERY"
    BROAD_MARKET_PARTICIPATION = "BROAD_MARKET_PARTICIPATION"
    RELATIVE_STRENGTH_DERIVATIVES = "RELATIVE_STRENGTH_DERIVATIVES"
    MULTI_TIMEFRAME_PULLBACK = "MULTI_TIMEFRAME_PULLBACK"


class ResearchActionV2(StrEnum):
    OPEN_LONG = "OPEN_LONG"
    WATCH = "WATCH"
    NO_ACTION = "NO_ACTION"


class CandidateVerdict(StrEnum):
    REJECT = "REJECT"
    WEAK = "WEAK"
    MIXED = "MIXED"
    PROMISING = "PROMISING"
    SHADOW_CANDIDATE = "SHADOW_CANDIDATE"


class FilterOutcome(StrEnum):
    ALLOW = "ALLOW"
    BLOCK = "BLOCK"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


class DerivativesResearchContext(FrozenModel):
    as_of: datetime
    funding_state: FundingState
    funding_rate: Decimal | None = None
    funding_observed_at: datetime | None = None
    oi_state: OIState
    oi_change_15m: Decimal | None = None
    oi_change_60m: Decimal | None = None
    oi_observed_at: datetime | None = None
    basis_state: BasisState
    basis_pct: Decimal | None = None
    basis_observed_at: datetime | None = None
    market_state: DerivativesMarketState
    prior_market_state: DerivativesMarketState | None = None
    provenance: tuple[str, ...] = ()
    evidence_fingerprints: tuple[str, ...] = ()

    _times = field_validator(
        "as_of", "funding_observed_at", "oi_observed_at", "basis_observed_at"
    )(_utc)


class MarketResearchContext(FrozenModel):
    as_of: datetime
    timeframe_observed_at: datetime | None = None
    breadth_observed_at: datetime | None = None
    relative_strength_observed_at: datetime | None = None
    stablecoin_observed_at: datetime | None = None
    return_5m: Decimal | None = None
    return_15m: Decimal | None = None
    return_1h: Decimal | None = None
    trend_5m: TrendState = TrendState.UNKNOWN
    trend_15m: TrendState = TrendState.UNKNOWN
    trend_1h: TrendState = TrendState.UNKNOWN
    trend_4h: TrendState = TrendState.UNKNOWN
    trend_1d: TrendState = TrendState.UNKNOWN
    momentum_15m: MomentumState = MomentumState.UNKNOWN
    volatility_15m: VolatilityState = VolatilityState.UNKNOWN
    volatility_1h: VolatilityState = VolatilityState.UNKNOWN
    alignment: AlignmentState = AlignmentState.INSUFFICIENT_DATA
    breadth_positive_1h: Decimal | None = Field(default=None, ge=0, le=1)
    breadth_positive_4h: Decimal | None = Field(default=None, ge=0, le=1)
    equal_weight_return_1h: Decimal | None = None
    leadership: LeadershipState = LeadershipState.INSUFFICIENT_DATA
    relative_strength_state: RelativeStrengthState = RelativeStrengthState.UNKNOWN
    relative_to_btc_1h: Decimal | None = None
    relative_to_eth_1h: Decimal | None = None
    relative_to_market_1h: Decimal | None = None
    usdt_state: StablecoinState = StablecoinState.UNKNOWN
    usdc_state: StablecoinState = StablecoinState.UNKNOWN
    four_hour_complete: bool = False
    one_day_complete: bool = False
    prior_volatility_stress: bool = False
    breadth_recovering: bool = False
    provenance: tuple[str, ...] = ()
    evidence_fingerprints: tuple[str, ...] = ()

    _times = field_validator(
        "as_of",
        "timeframe_observed_at",
        "breadth_observed_at",
        "relative_strength_observed_at",
        "stablecoin_observed_at",
    )(_utc)


class StrategyEvidence(FrozenModel):
    symbol: Symbol
    as_of: datetime
    derivatives: DerivativesResearchContext | None
    market: MarketResearchContext | None
    baseline_entry_eligible: bool = False
    source: str = "POINT_IN_TIME_RESEARCH"

    _as_of = field_validator("as_of")(_utc)

    @model_validator(mode="after")
    def temporal_integrity(self):
        if self.derivatives is not None:
            times = (
                self.derivatives.as_of,
                self.derivatives.funding_observed_at,
                self.derivatives.oi_observed_at,
                self.derivatives.basis_observed_at,
            )
            if any(value is not None and value > self.as_of for value in times):
                raise ValueError("future derivatives evidence is forbidden")
        if self.market is not None and self.market.as_of > self.as_of:
            raise ValueError("future market context is forbidden")
        if self.market is not None:
            market_times = (
                self.market.timeframe_observed_at,
                self.market.breadth_observed_at,
                self.market.relative_strength_observed_at,
                self.market.stablecoin_observed_at,
            )
            if any(value is not None and value > self.as_of for value in market_times):
                raise ValueError("future market component is forbidden")
        return self


class StrategyExplanation(FrozenModel):
    strategy_id: str
    as_of: datetime
    symbol: Symbol
    entry_conditions: dict[str, bool | None]
    derivatives_context: dict[str, Any]
    timeframe_context: dict[str, Any]
    breadth: dict[str, Any]
    relative_strength: dict[str, Any]
    stablecoin_state: dict[str, Any]
    risk_decision: str
    exit_protocol: str
    reason_codes: tuple[str, ...]
    fingerprint: str = Field(min_length=64, max_length=64)

    _as_of = field_validator("as_of")(_utc)

    @model_validator(mode="after")
    def fingerprint_matches(self):
        if fingerprint(self.model_dump(mode="python", exclude={"fingerprint"})) != self.fingerprint:
            raise ValueError("strategy explanation fingerprint mismatch")
        return self


class StrategyDecisionV2(FrozenModel):
    strategy_id: str
    strategy_version: str
    config_fingerprint: str = Field(min_length=64, max_length=64)
    symbol: Symbol
    as_of: datetime
    action: ResearchActionV2
    reason_codes: tuple[str, ...]
    explanation: StrategyExplanation
    fingerprint: str = Field(min_length=64, max_length=64)

    _as_of = field_validator("as_of")(_utc)

    @model_validator(mode="after")
    def fingerprint_matches(self):
        if fingerprint(self.model_dump(mode="python", exclude={"fingerprint"})) != self.fingerprint:
            raise ValueError("strategy decision fingerprint mismatch")
        return self


class StrategySpecV2(FrozenModel):
    strategy_id: str
    version: str
    family: V2StrategyFamily
    kind: str
    config: dict[str, Any]
    config_fingerprint: str = Field(min_length=64, max_length=64)
    required_context: tuple[str, ...]

    @model_validator(mode="after")
    def config_matches(self):
        if fingerprint(self.config) != self.config_fingerprint:
            raise ValueError("strategy v2 config fingerprint mismatch")
        return self


class CandidateGate(FrozenModel):
    version: str = "shadow-candidate-gate-v1"
    minimum_trades: int = 30
    minimum_coverage: Decimal = Decimal("0.80")
    minimum_net_expectancy_rub: Decimal = Decimal("0")
    minimum_profit_factor: Decimal = Decimal("1")
    minimum_return_over_cash_pct: Decimal = Decimal("0")
    maximum_drawdown_pct: Decimal = Decimal("0.10")
    maximum_cost_to_gross_profit: Decimal = Decimal("0.50")
    minimum_profitable_symbols: int = 3
    maximum_symbol_concentration: Decimal = Decimal("0.50")
    minimum_active_chronological_blocks: int = 2

    @property
    def config_fingerprint(self) -> str:
        return fingerprint(self)


class SourceCoverage(FrozenModel):
    data_type: str
    available_start: datetime | None = None
    available_end: datetime | None = None
    observation_count: int = Field(ge=0)
    symbols: int = Field(ge=0)
    provenance: tuple[str, ...] = ()
    historical_series: bool
    quality: str
    notes: tuple[str, ...] = ()

    _times = field_validator("available_start", "available_end")(_utc)


class HistoricalOverlapAudit(FrozenModel):
    version: str = "strategy-research-v2-overlap-audit-v1"
    audited_at: datetime
    configured_start: datetime
    configured_end: datetime
    sources: tuple[SourceCoverage, ...]
    joint_start: datetime | None = None
    joint_end: datetime | None = None
    joint_evaluable_minutes: int = Field(ge=0)
    financial_primary_run_allowed: bool
    reason_codes: tuple[str, ...]
    dataset_fingerprint: str = Field(min_length=64, max_length=64)
    fingerprint: str = Field(min_length=64, max_length=64)

    _times = field_validator(
        "audited_at", "configured_start", "configured_end", "joint_start", "joint_end"
    )(_utc)

    @model_validator(mode="after")
    def valid_audit(self):
        if self.financial_primary_run_allowed and self.joint_evaluable_minutes <= 0:
            raise ValueError("financial run cannot be allowed without overlap")
        if fingerprint(self.model_dump(mode="python", exclude={"fingerprint"})) != self.fingerprint:
            raise ValueError("overlap audit fingerprint mismatch")
        return self


class OverlapAuditCorrection(FrozenModel):
    version: str = "strategy-research-v2-overlap-audit-correction-v1"
    created_at: datetime
    corrects_audit_fingerprint: str = Field(min_length=64, max_length=64)
    reason: str
    corrected_audit: HistoricalOverlapAudit
    financial_conclusion_changed: bool = False
    fingerprint: str = Field(min_length=64, max_length=64)

    _created = field_validator("created_at")(_utc)

    @model_validator(mode="after")
    def valid_correction(self):
        if fingerprint(self.model_dump(mode="python", exclude={"fingerprint"})) != self.fingerprint:
            raise ValueError("overlap audit correction fingerprint mismatch")
        return self


class StrategyResearchV2Manifest(FrozenModel):
    version: str = "strategy-research-v2-preregistration-v1"
    phase: str = "9.4"
    mode: str = "RESEARCH_ONLY"
    created_at: datetime
    symbols: tuple[Symbol, ...]
    strategies: tuple[StrategySpecV2, ...]
    overlap_audit_fingerprint: str = Field(min_length=64, max_length=64)
    dataset_fingerprint: str = Field(min_length=64, max_length=64)
    execution: ExecutionAssumptions
    execution_fingerprint: str = Field(min_length=64, max_length=64)
    risk_config: dict[str, Any]
    risk_fingerprint: str = Field(min_length=64, max_length=64)
    exit_config: SharedExitConfig
    exit_fingerprint: str = Field(min_length=64, max_length=64)
    candidate_gate: CandidateGate
    candidate_gate_fingerprint: str = Field(min_length=64, max_length=64)
    primary_financial_run_allowed: bool
    configured_period_start: datetime
    configured_period_end: datetime
    cost_assumptions: dict[str, str]
    temporal_policy: str = "temporal-integrity-v1"
    seed: int = 0
    workers: int = 1
    gpu_enabled: bool = False
    fingerprint: str = Field(min_length=64, max_length=64)

    _times = field_validator("created_at", "configured_period_start", "configured_period_end")(_utc)

    @model_validator(mode="after")
    def immutable_contract(self):
        if fingerprint(self.execution) != self.execution_fingerprint:
            raise ValueError("execution fingerprint mismatch")
        if fingerprint(self.risk_config) != self.risk_fingerprint:
            raise ValueError("risk fingerprint mismatch")
        if fingerprint(self.exit_config) != self.exit_fingerprint:
            raise ValueError("exit fingerprint mismatch")
        if self.candidate_gate.config_fingerprint != self.candidate_gate_fingerprint:
            raise ValueError("candidate gate fingerprint mismatch")
        if fingerprint(self.model_dump(mode="python", exclude={"fingerprint"})) != self.fingerprint:
            raise ValueError("strategy v2 manifest fingerprint mismatch")
        return self


class CoverageAwareMetrics(FrozenModel):
    configured_start: datetime
    configured_end: datetime
    total_market_minutes: int = Field(ge=0)
    eligible_context_minutes: int = Field(ge=0)
    ineligible_minutes_missing_data: int = Field(ge=0)
    coverage_ratio: Decimal = Field(ge=0, le=1)
    valid_decision_opportunities: int = Field(ge=0)
    insufficient_data_blocks: int = Field(ge=0)
    denominator: str

    _times = field_validator("configured_start", "configured_end")(_utc)


class FinancialResearchMetrics(FrozenModel):
    trades: int = Field(ge=0)
    initial_capital_rub: Decimal
    ending_capital_rub: Decimal
    net_pnl_rub: Decimal
    return_pct: Decimal
    win_rate: Decimal | None = Field(default=None, ge=0, le=1)
    gross_profit_rub: Decimal = Field(ge=0)
    gross_loss_rub: Decimal = Field(ge=0)
    fees_rub: Decimal = Field(ge=0)
    spread_slippage_rub: Decimal = Field(ge=0)
    turnover_rub: Decimal = Field(ge=0)
    profit_factor: Decimal | None = Field(default=None, ge=0)
    average_win_rub: Decimal | None = None
    average_loss_rub: Decimal | None = None
    gross_expectancy_rub: Decimal | None = None
    net_expectancy_after_costs_rub: Decimal | None = None
    max_drawdown_rub: Decimal = Field(ge=0)
    max_drawdown_pct: Decimal = Field(ge=0)
    exposure_ratio: Decimal = Field(ge=0, le=1)
    average_holding_minutes: Decimal | None = None
    median_holding_minutes: Decimal | None = None
    trades_per_day: Decimal = Field(ge=0)
    rejected_entries: int = Field(ge=0)
    return_per_drawdown: Decimal | None = None
    cost_to_gross_profit_ratio: Decimal | None = None
    profitable_symbols: int = Field(ge=0)
    symbol_concentration: Decimal | None = Field(default=None, ge=0, le=1)


class ScopeResult(FrozenModel):
    trades: int = Field(ge=0)
    net_pnl_rub: Decimal
    expectancy_rub: Decimal | None = None
    max_drawdown_rub: Decimal = Field(ge=0)
    context_coverage: Decimal = Field(ge=0, le=1)


class StrategySanityResult(FrozenModel):
    strategy_id: str
    config_fingerprint: str = Field(min_length=64, max_length=64)
    decisions: tuple[StrategyDecisionV2, ...]
    coverage: CoverageAwareMetrics
    financial_metrics: FinancialResearchMetrics
    by_symbol: dict[str, ScopeResult]
    by_chronological_block: dict[str, ScopeResult]
    context_contribution: dict[str, int]
    verdict: CandidateVerdict
    gate_failures: tuple[str, ...]


class CandidateSelection(FrozenModel):
    outcome: str
    candidates: tuple[str, ...]
    gate_fingerprint: str = Field(min_length=64, max_length=64)
    reasons: tuple[str, ...]
    fingerprint: str = Field(min_length=64, max_length=64)

    @model_validator(mode="after")
    def valid_selection(self):
        if self.outcome == "NO_SHADOW_CANDIDATES" and self.candidates:
            raise ValueError("empty outcome cannot contain candidates")
        if fingerprint(self.model_dump(mode="python", exclude={"fingerprint"})) != self.fingerprint:
            raise ValueError("candidate selection fingerprint mismatch")
        return self


class StrategyResearchV2Report(FrozenModel):
    phase: str = "9.4"
    mode: str = "BOUNDED_FUNCTIONAL_SANITY"
    started_at: datetime
    completed_at: datetime
    manifest_fingerprint: str = Field(min_length=64, max_length=64)
    overlap_audit: HistoricalOverlapAudit
    results: tuple[StrategySanityResult, ...]
    candidate_selection: CandidateSelection
    primary_financial_run_executed: bool = False
    rows_processed: int = Field(ge=0)
    runtime_seconds: float = Field(ge=0)
    peak_rss_mb: float = Field(ge=0)
    average_cpu_percent: float = Field(ge=0)
    gpu_used: bool = False
    database_writes: int = Field(default=0, ge=0)
    warnings: tuple[str, ...]
    result_fingerprint: str = Field(min_length=64, max_length=64)

    _times = field_validator("started_at", "completed_at")(_utc)

    @model_validator(mode="after")
    def valid_result(self):
        if self.primary_financial_run_executed and not self.overlap_audit.financial_primary_run_allowed:
            raise ValueError("financial run violates overlap audit")
        payload = self.model_dump(mode="python", exclude={"result_fingerprint"})
        if fingerprint(payload) != self.result_fingerprint:
            raise ValueError("strategy research v2 result fingerprint mismatch")
        return self


def seal(model_type, **values):
    values["fingerprint"] = fingerprint(values)
    return model_type.model_validate(values)
