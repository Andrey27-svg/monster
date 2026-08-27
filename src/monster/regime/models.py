from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator

from monster.market.models import Symbol


class DataAvailability(StrEnum):
    AVAILABLE = "AVAILABLE"
    MISSING = "MISSING"
    STALE = "STALE"
    DEGRADED = "DEGRADED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class RegimeState(StrEnum):
    BULL_TREND = "BULL_TREND"
    BEAR_TREND = "BEAR_TREND"
    SIDEWAYS = "SIDEWAYS"
    HIGH_VOLATILITY = "HIGH_VOLATILITY"
    TRANSITION = "TRANSITION"
    UNCERTAIN = "UNCERTAIN"


class ShockState(StrEnum):
    NORMAL = "NORMAL"
    CAUTION = "CAUTION"
    DEFENSIVE = "DEFENSIVE"
    HALT = "HALT"
    UNKNOWN = "UNKNOWN"


class RecommendedRiskAction(StrEnum):
    ALLOW_NORMAL = "ALLOW_NORMAL"
    REDUCE_NEW_RISK = "REDUCE_NEW_RISK"
    BLOCK_NEW_LONGS = "BLOCK_NEW_LONGS"
    NO_NEW_RISK = "NO_NEW_RISK"
    NO_NEW_RISK_RECOMMENDED = "NO_NEW_RISK_RECOMMENDED"


class SystemicAnchor(BaseModel):
    model_config = ConfigDict(frozen=True)

    symbol: Symbol
    availability: DataAvailability
    return_1m: float | None = None
    return_5m: float | None = None
    return_15m: float | None = None
    return_60m: float | None = None
    trend_score: float | None = Field(default=None, ge=-1, le=1)


class BreadthMetrics(BaseModel):
    model_config = ConfigDict(frozen=True)

    positive_5m: float = Field(ge=0, le=1)
    positive_15m: float = Field(ge=0, le=1)
    positive_60m: float = Field(ge=0, le=1)
    below_ema20: float = Field(ge=0, le=1)
    below_ema50: float = Field(ge=0, le=1)
    strong_negative_momentum: float = Field(ge=0, le=1)
    strong_positive_momentum: float = Field(ge=0, le=1)
    median_return_15m: float


class CorrelationMetrics(BaseModel):
    model_config = ConfigDict(frozen=True)

    median_to_btc: float | None = Field(default=None, ge=-1, le=1)
    median_pairwise: float | None = Field(default=None, ge=-1, le=1)
    pairs_available: int = Field(ge=0)


class VolatilityMetrics(BaseModel):
    model_config = ConfigDict(frozen=True)

    current_median: float | None = Field(default=None, ge=0)
    past_median: float | None = Field(default=None, ge=0)
    past_mad: float | None = Field(default=None, ge=0)
    ratio: float | None = Field(default=None, ge=0)
    robust_zscore: float | None = None


class DispersionMetrics(BaseModel):
    model_config = ConfigDict(frozen=True)

    median_return_15m: float | None = None
    mad_return_15m: float | None = Field(default=None, ge=0)
    iqr_return_15m: float | None = Field(default=None, ge=0)
    max_absolute_deviation: float | None = Field(default=None, ge=0)


class MarketRegimeSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    snapshot_version: str = "market-regime-snapshot-v1"
    as_of: datetime
    regime: RegimeState
    trend_score: float = Field(ge=-1, le=1)
    breadth_score: float = Field(ge=-1, le=1)
    volatility_score: float = Field(ge=0, le=1)
    correlation_score: float = Field(ge=0, le=1)
    dispersion_score: float = Field(ge=0, le=1)
    liquidity_score: float | None = Field(default=None, ge=0, le=1)
    cross_exchange_score: float | None = Field(default=None, ge=0, le=1)
    data_quality_score: float = Field(ge=0, le=1)
    breadth: BreadthMetrics | None
    correlation: CorrelationMetrics | None
    volatility: VolatilityMetrics | None
    dispersion: DispersionMetrics | None
    btc_state: SystemicAnchor
    eth_state: SystemicAnchor
    symbols_available: int = Field(ge=0)
    symbols_total: int = Field(ge=1)
    availability: dict[str, DataAvailability]
    version: str
    config_fingerprint: str = Field(min_length=64, max_length=64)
    input_fingerprint: str = Field(min_length=64, max_length=64)
    source_fingerprints: dict[str, str]
    reason_codes: tuple[str, ...]
    snapshot_fingerprint: str = Field(min_length=64, max_length=64)

    @field_validator("as_of")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("as_of must be timezone-aware")
        return value.astimezone(UTC)


class SystemicShockSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    snapshot_version: str = "systemic-shock-snapshot-v1"
    as_of: datetime
    state: ShockState
    raw_state: ShockState
    shock_score: float = Field(ge=0, le=1)
    anchor_downside_score: float = Field(ge=0, le=1)
    breadth_collapse_score: float = Field(ge=0, le=1)
    correlation_spike_score: float = Field(ge=0, le=1)
    volatility_spike_score: float = Field(ge=0, le=1)
    liquidity_deterioration_score: float | None = Field(default=None, ge=0, le=1)
    cross_exchange_confirmation_score: float | None = Field(default=None, ge=0, le=1)
    data_failure_score: float = Field(ge=0, le=1)
    recommended_risk_action: RecommendedRiskAction
    new_risk_multiplier: float = Field(ge=0, le=1)
    allows_risk_reduction: bool = True
    shadow_mode: bool = True
    availability: dict[str, DataAvailability]
    version: str
    config_fingerprint: str = Field(min_length=64, max_length=64)
    regime_fingerprint: str = Field(min_length=64, max_length=64)
    input_fingerprint: str = Field(min_length=64, max_length=64)
    reason_codes: tuple[str, ...]
    previous_state: ShockState | None = None
    transition_applied: bool = False
    dwell_steps: int = Field(ge=0)
    snapshot_fingerprint: str = Field(min_length=64, max_length=64)

    @field_validator("as_of")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("as_of must be timezone-aware")
        return value.astimezone(UTC)


class RegimeShockObservation(BaseModel):
    model_config = ConfigDict(frozen=True)

    regime: MarketRegimeSnapshot
    shock: SystemicShockSnapshot
    dataset_fingerprint: str | None = None
    manifest_fingerprint: str | None = None
    observation_fingerprint: str = Field(min_length=64, max_length=64)


class ShockTransitionCheckpoint(BaseModel):
    model_config = ConfigDict(frozen=True)

    state: ShockState | None = None
    dwell_steps: int = 0
    pending_state: ShockState | None = None
    pending_steps: int = 0
    last_as_of: datetime | None = None
    config_fingerprint: str = Field(min_length=64, max_length=64)
