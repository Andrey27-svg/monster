from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator

from monster.market.models import Symbol


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, allow_inf_nan=False)


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("pump timestamps must be timezone-aware")
    return value.astimezone(UTC)


class PumpState(StrEnum):
    NONE = "NONE"
    EARLY_EXPANSION = "EARLY_EXPANSION"
    BROAD_MOVE = "BROAD_MOVE"
    STRONG_PUMP = "STRONG_PUMP"
    EXTREME_PUMP = "EXTREME_PUMP"
    REVERSAL_RISK = "REVERSAL_RISK"
    UNKNOWN_DATA = "UNKNOWN_DATA"


class PumpDirection(StrEnum):
    UP = "UP"
    DOWN = "DOWN"
    MIXED = "MIXED"


class CrossExchangeState(StrEnum):
    CONFIRMED = "CONFIRMED"
    DIVERGENT = "DIVERGENT"
    NOT_AVAILABLE = "NOT_AVAILABLE"


class PumpAssetEvidence(FrozenModel):
    symbol: Symbol
    as_of: datetime
    return_1m_fraction: Decimal
    return_5m_fraction: Decimal
    return_15m_fraction: Decimal
    return_60m_fraction: Decimal
    acceleration_fraction: Decimal
    volume_ratio: Decimal | None
    volume_z_score: Decimal | None
    realized_volatility_expansion_ratio: Decimal | None
    atr_expansion_ratio: Decimal | None
    recent_high_breakout: bool
    recent_low_breakout: bool
    above_short_trend: bool
    fingerprint: str

    _as_of = field_validator("as_of")(_utc)


class PumpEvent(FrozenModel):
    event_id: str
    detector_version: str
    detected_at: datetime
    started_at_estimate: datetime
    direction: PumpDirection
    severity: PumpState
    leader_assets: tuple[Symbol, ...]
    participating_assets: tuple[Symbol, ...]
    configured_symbols: int = Field(gt=0)
    eligible_symbols: int = Field(ge=0)
    participating_count: int = Field(ge=0)
    breadth_fraction: Decimal
    breadth_percent: Decimal
    percent_universe_positive: Decimal
    percent_universe_above_short_trend: Decimal
    btc_return_15m_fraction: Decimal | None
    eth_return_15m_fraction: Decimal | None
    universe_median_return_15m_fraction: Decimal | None
    volume_expansion_ratio: Decimal | None
    volatility_expansion_ratio: Decimal | None
    cross_exchange_state: CrossExchangeState
    derivatives_context: str
    regime: str | None
    shock: str | None
    evidence_ids: tuple[str, ...]
    detection_latency_seconds: int = Field(ge=0)
    breadth_denominator_explanation: str
    fingerprint: str

    _times = field_validator("detected_at", "started_at_estimate")(_utc)


class PumpDetection(FrozenModel):
    as_of: datetime
    state: PumpState
    direction: PumpDirection
    event: PumpEvent | None
    eligible_symbols: int
    configured_symbols: int
    reason: str
    asset_evidence: tuple[PumpAssetEvidence, ...]

    _as_of = field_validator("as_of")(_utc)
