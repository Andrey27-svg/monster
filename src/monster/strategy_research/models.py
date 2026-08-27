from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from monster.common.fingerprint import fingerprint
from monster.experiment.models import ResourceObservation, ResourcePolicy
from monster.features.models import FeatureSnapshot, FeatureState
from monster.market.models import Symbol, Timeframe
from monster.replay.models import ExecutionAssumptions
from monster.universe.models import MarketType


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class ResearchAction(StrEnum):
    WATCH = "WATCH"
    OPEN_LONG = "OPEN_LONG"
    HOLD = "HOLD"
    PARTIAL_CLOSE = "PARTIAL_CLOSE"
    CLOSE = "CLOSE"
    NO_ACTION = "NO_ACTION"


class StrategyFamily(StrEnum):
    TREND_FOLLOWING = "TREND_FOLLOWING"
    BREAKOUT = "BREAKOUT"
    MEAN_REVERSION = "MEAN_REVERSION"
    VOLATILITY_EXPANSION = "VOLATILITY_EXPANSION"
    RELATIVE_STRENGTH = "RELATIVE_STRENGTH"
    MULTI_HORIZON_MOMENTUM = "MULTI_HORIZON_MOMENTUM"
    CONTROL = "CONTROL"
    BASELINE_REFERENCE = "BASELINE_REFERENCE"


class ResearchVerdict(StrEnum):
    PROMISING = "PROMISING"
    MIXED = "MIXED"
    WEAK = "WEAK"
    REJECT = "REJECT"


class BenchmarkReturns(FrozenModel):
    as_of: datetime
    return_5m: float
    return_15m: float
    return_60m: float
    source_symbols: tuple[Symbol, ...]

    @field_validator("as_of")
    @classmethod
    def utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("benchmark timestamp must be timezone-aware")
        return value.astimezone(UTC)


class ResearchMarketState(FrozenModel):
    symbol: Symbol
    as_of: datetime
    market_type: MarketType = MarketType.SPOT
    timeframe: Timeframe = Timeframe.ONE_MINUTE
    feature_snapshot: FeatureSnapshot
    benchmark: BenchmarkReturns | None = None
    prior_20_high: float | None = None
    prior_20_low: float | None = None
    prior_20_range_pct: float | None = None
    previous_realized_15m: float | None = None

    @field_validator("as_of")
    @classmethod
    def utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("research market timestamp must be timezone-aware")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def point_in_time(self):
        snapshot = self.feature_snapshot
        if snapshot.symbol is not self.symbol or snapshot.timeframe is not self.timeframe:
            raise ValueError("feature identity does not match research state")
        if snapshot.source_candle_close_time is not None and snapshot.source_candle_close_time > self.as_of:
            raise ValueError("future feature snapshot is forbidden")
        if snapshot.calculated_at > self.as_of:
            raise ValueError("future feature calculation is forbidden")
        if not snapshot.data_quality.closed_candles_only:
            raise ValueError("forming candle is forbidden")
        if self.benchmark is not None and self.benchmark.as_of > self.as_of:
            raise ValueError("future benchmark is forbidden")
        return self

    @property
    def ready(self) -> bool:
        return (
            self.feature_snapshot.data_quality.state is FeatureState.READY
            and self.feature_snapshot.features is not None
            and self.feature_snapshot.data_quality.is_fresh
        )


class ResearchDecision(FrozenModel):
    strategy_id: str
    strategy_version: str
    config_fingerprint: str = Field(min_length=64, max_length=64)
    symbol: Symbol
    as_of: datetime
    action: ResearchAction
    reason_codes: tuple[str, ...]
    signal_strength: Decimal | None = Field(default=None, ge=0)


class ResearchStrategySpec(FrozenModel):
    strategy_id: str
    strategy_version: str
    family: StrategyFamily
    config: dict[str, Any]
    config_fingerprint: str = Field(min_length=64, max_length=64)
    required_features: tuple[str, ...]
    supported_market_types: tuple[MarketType, ...] = (MarketType.SPOT,)
    supported_timeframes: tuple[Timeframe, ...] = (Timeframe.ONE_MINUTE,)
    warmup_candles: int = Field(default=500, ge=61)

    @model_validator(mode="after")
    def fingerprint_matches(self):
        if fingerprint(self.config) != self.config_fingerprint:
            raise ValueError("strategy config fingerprint mismatch")
        return self


class SharedExitConfig(FrozenModel):
    version: str = "research-shared-exit-v1"
    stop_atr_multiple: Decimal = Decimal("2")
    recent_low_atr_buffer: Decimal = Decimal("0.25")
    partial_reward_risk: Decimal = Decimal("1")
    full_reward_risk: Decimal = Decimal("2")
    partial_fraction: Decimal = Decimal("0.5")
    max_holding_minutes: int = 60


class ResearchManifest(FrozenModel):
    manifest_version: str = "alternative-strategy-research-v1"
    experiment_id: str
    created_at: datetime
    dataset_start: datetime
    dataset_end: datetime
    dataset_fingerprint: str = Field(min_length=64, max_length=64)
    dataset_manifest_fingerprint: str = Field(min_length=64, max_length=64)
    universe_fingerprint: str = Field(min_length=64, max_length=64)
    symbols: tuple[Symbol, ...]
    strategies: tuple[ResearchStrategySpec, ...]
    execution: ExecutionAssumptions
    execution_config_fingerprint: str = Field(min_length=64, max_length=64)
    risk_config: dict[str, Any]
    risk_config_fingerprint: str = Field(min_length=64, max_length=64)
    exit_config: SharedExitConfig
    exit_config_fingerprint: str = Field(min_length=64, max_length=64)
    temporal_policy_version: str = "temporal-integrity-v1"
    code_version: str = "phase9.1.1-research-pack-v1"
    seed: int = 0
    resource_policy: ResourcePolicy
    fingerprint: str = Field(min_length=64, max_length=64)

    @field_validator("created_at", "dataset_start", "dataset_end")
    @classmethod
    def utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("manifest timestamps must be timezone-aware")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def immutable_fingerprints(self):
        if fingerprint(self.execution) != self.execution_config_fingerprint:
            raise ValueError("execution fingerprint mismatch")
        if fingerprint(self.risk_config) != self.risk_config_fingerprint:
            raise ValueError("risk fingerprint mismatch")
        if fingerprint(self.exit_config) != self.exit_config_fingerprint:
            raise ValueError("exit fingerprint mismatch")
        payload = self.model_dump(mode="python", exclude={"fingerprint"})
        if fingerprint(payload) != self.fingerprint:
            raise ValueError("research manifest fingerprint mismatch")
        return self


class ResearchTrade(FrozenModel):
    trade_id: str
    strategy_id: str
    symbol: Symbol
    opened_at: datetime
    closed_at: datetime
    entry_price_usdt: Decimal
    exit_price_usdt: Decimal
    gross_pnl_rub: Decimal
    fees_rub: Decimal = Field(ge=0)
    spread_slippage_costs_rub: Decimal = Field(ge=0)
    net_pnl_rub: Decimal
    turnover_rub: Decimal = Field(ge=0)
    holding_period: timedelta
    exit_reason: str
    chronological_block: str


class ScopeMetrics(FrozenModel):
    trades: int = Field(ge=0)
    gross_pnl_rub: Decimal
    net_pnl_rub: Decimal
    fees_rub: Decimal = Field(ge=0)
    gross_expectancy_rub: Decimal | None = None
    net_expectancy_after_costs_rub: Decimal | None = None
    max_drawdown_rub: Decimal = Field(ge=0)


class StrategyMetrics(FrozenModel):
    initial_capital_rub: Decimal
    ending_capital_rub: Decimal
    net_pnl_rub: Decimal
    return_pct: Decimal
    closed_trades: int = Field(ge=0)
    win_rate: Decimal | None = Field(default=None, ge=0, le=1)
    gross_profit_rub: Decimal = Field(ge=0)
    gross_loss_rub: Decimal = Field(ge=0)
    fees_rub: Decimal = Field(ge=0)
    spread_slippage_costs_rub: Decimal = Field(ge=0)
    turnover_rub: Decimal = Field(ge=0)
    profit_factor: Decimal | None = Field(default=None, ge=0)
    average_win_rub: Decimal | None = None
    average_loss_rub: Decimal | None = None
    gross_expectancy_rub: Decimal | None = None
    net_expectancy_after_costs_rub: Decimal | None = None
    max_drawdown_rub: Decimal = Field(ge=0)
    max_drawdown_pct: Decimal = Field(ge=0)
    exposure_ratio: Decimal = Field(ge=0, le=1)
    average_holding_period: timedelta | None = None
    median_holding_period: timedelta | None = None
    trades_per_day: Decimal = Field(ge=0)
    rejection_count: int = Field(ge=0)
    return_per_drawdown: Decimal | None = None
    cost_to_gross_profit_ratio: Decimal | None = None
    profitable_symbols_pct: Decimal = Field(ge=0, le=1)
    symbol_concentration: Decimal | None = Field(default=None, ge=0, le=1)


class StrategyResearchReport(FrozenModel):
    strategy_id: str
    family: StrategyFamily
    config_fingerprint: str
    metrics: StrategyMetrics
    by_symbol: dict[str, ScopeMetrics]
    by_chronological_block: dict[str, ScopeMetrics]
    action_counts: dict[str, int]
    verdict: ResearchVerdict
    warnings: tuple[str, ...] = ()


class StrategyOverlap(FrozenModel):
    left_strategy_id: str
    right_strategy_id: str
    left_entries: int = Field(ge=0)
    right_entries: int = Field(ge=0)
    exact_entry_overlap: int = Field(ge=0)
    jaccard: Decimal = Field(ge=0, le=1)


class ResearchComparison(FrozenModel):
    manifest: ResearchManifest
    reports: tuple[StrategyResearchReport, ...]
    overlap: tuple[StrategyOverlap, ...]
    started_at: datetime
    completed_at: datetime
    replay_runtime_seconds: float = Field(ge=0)
    resource: ResourceObservation
    dataset_telemetry: dict[str, Any]
    exploratory_only: bool = True
    result_fingerprint: str = Field(min_length=64, max_length=64)

    @model_validator(mode="after")
    def result_matches(self):
        payload = {
            "manifest_fingerprint": self.manifest.fingerprint,
            "reports": self.reports,
            "overlap": self.overlap,
        }
        if fingerprint(payload) != self.result_fingerprint:
            raise ValueError("research result fingerprint mismatch")
        return self
