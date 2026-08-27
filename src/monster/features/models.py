from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from monster.market.models import Symbol, Timeframe


class FeatureState(StrEnum):
    READY = "ready"
    INSUFFICIENT_DATA = "insufficient_data"
    INVALID_DATA = "invalid_data"


class DataQuality(BaseModel):
    model_config = ConfigDict(frozen=True)

    state: FeatureState
    candle_count: int = Field(ge=0)
    required_candle_count: int = Field(ge=1)
    missing_candle_count: int = Field(ge=0)
    is_fresh: bool
    age_seconds: float | None = Field(default=None, ge=0)
    is_contiguous: bool
    closed_candles_only: bool
    issues: tuple[str, ...] = ()


class ReturnFeatures(BaseModel):
    model_config = ConfigDict(frozen=True)

    return_1m: float
    return_5m: float
    return_15m: float
    return_60m: float


class MovingAverageFeatures(BaseModel):
    model_config = ConfigDict(frozen=True)

    sma_20: float
    sma_50: float
    ema_20: float
    ema_50: float


class BollingerFeatures(BaseModel):
    model_config = ConfigDict(frozen=True)

    middle: float
    upper: float
    lower: float
    bandwidth: float
    position: float


class VolatilityFeatures(BaseModel):
    model_config = ConfigDict(frozen=True)

    realized_15m: float
    realized_60m: float
    atr_14: float


class MomentumFeatures(BaseModel):
    model_config = ConfigDict(frozen=True)

    momentum_5m: float
    momentum_15m: float
    momentum_60m: float


class VolumeFeatures(BaseModel):
    model_config = ConfigDict(frozen=True)

    average_volume_20: float
    volume_ratio: float
    volume_zscore: float
    average_quote_volume_20: float | None
    quote_volume_ratio: float | None
    quote_volume_zscore: float | None


class MarketStructureFeatures(BaseModel):
    model_config = ConfigDict(frozen=True)

    distance_from_sma_20: float
    distance_from_sma_50: float
    ema_20_vs_ema_50: float
    current_close: float = Field(gt=0)
    recent_20_high: float
    recent_20_low: float
    recent_20_range: float
    recent_20_range_pct: float
    distance_from_recent_20_high: float
    distance_from_recent_20_low: float


class FeatureValues(BaseModel):
    model_config = ConfigDict(frozen=True)

    returns: ReturnFeatures
    moving_averages: MovingAverageFeatures
    rsi_14: float
    bollinger: BollingerFeatures
    volatility: VolatilityFeatures
    momentum: MomentumFeatures
    volume: VolumeFeatures
    market_structure: MarketStructureFeatures


class FeatureSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    symbol: Symbol
    timeframe: Timeframe
    timestamp: datetime | None
    calculated_at: datetime
    source_candle_open_time: datetime | None
    source_candle_close_time: datetime | None
    data_quality: DataQuality
    features: FeatureValues | None
