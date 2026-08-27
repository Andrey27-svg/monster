from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from monster.common.fingerprint import fingerprint
from monster.market.models import Symbol


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class ContextTimeframe(StrEnum):
    ONE_MINUTE = "1m"
    FIVE_MINUTES = "5m"
    FIFTEEN_MINUTES = "15m"
    ONE_HOUR = "1h"
    FOUR_HOURS = "4h"
    ONE_DAY = "1d"

    @property
    def minutes(self) -> int:
        return {
            self.ONE_MINUTE: 1,
            self.FIVE_MINUTES: 5,
            self.FIFTEEN_MINUTES: 15,
            self.ONE_HOUR: 60,
            self.FOUR_HOURS: 240,
            self.ONE_DAY: 1440,
        }[self]

    @property
    def duration(self) -> timedelta:
        return timedelta(minutes=self.minutes)


class ProvenanceMode(StrEnum):
    LIVE_OBSERVED = "LIVE_OBSERVED"
    BACKFILLED = "BACKFILLED"
    RECONSTRUCTED = "RECONSTRUCTED"


class CandleStatus(StrEnum):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    UNAVAILABLE = "UNAVAILABLE"


class TrendState(StrEnum):
    STRONG_DOWN = "STRONG_DOWN"
    DOWN = "DOWN"
    FLAT = "FLAT"
    UP = "UP"
    STRONG_UP = "STRONG_UP"
    UNKNOWN = "UNKNOWN"


class VolatilityState(StrEnum):
    LOW = "LOW"
    NORMAL = "NORMAL"
    HIGH = "HIGH"
    EXTREME = "EXTREME"
    UNKNOWN = "UNKNOWN"


class MomentumState(StrEnum):
    NEGATIVE = "NEGATIVE"
    NEUTRAL = "NEUTRAL"
    POSITIVE = "POSITIVE"
    UNKNOWN = "UNKNOWN"


class AlignmentState(StrEnum):
    FULL_BULL_ALIGNMENT = "FULL_BULL_ALIGNMENT"
    BULL_LEAN = "BULL_LEAN"
    MIXED = "MIXED"
    BEAR_LEAN = "BEAR_LEAN"
    FULL_BEAR_ALIGNMENT = "FULL_BEAR_ALIGNMENT"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


class RelativeStrengthState(StrEnum):
    VERY_WEAK = "VERY_WEAK"
    WEAK = "WEAK"
    NEUTRAL = "NEUTRAL"
    STRONG = "STRONG"
    VERY_STRONG = "VERY_STRONG"
    UNKNOWN = "UNKNOWN"


class LeadershipState(StrEnum):
    NARROW_BTC_LED = "NARROW_BTC_LED"
    ETH_LED = "ETH_LED"
    ALT_LED_RISK_ON = "ALT_LED_RISK_ON"
    BROAD_PARTICIPATION = "BROAD_PARTICIPATION"
    NARROW_MARKET = "NARROW_MARKET"
    RISK_OFF = "RISK_OFF"
    MIXED = "MIXED"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


class StablecoinState(StrEnum):
    PEGGED = "PEGGED"
    SLIGHT_PREMIUM = "SLIGHT_PREMIUM"
    SLIGHT_DISCOUNT = "SLIGHT_DISCOUNT"
    DEPEG_RISK = "DEPEG_RISK"
    SEVERE_DEPEG = "SEVERE_DEPEG"
    UNKNOWN = "UNKNOWN"


class ContextHealthState(StrEnum):
    HEALTHY = "HEALTHY"
    PARTIAL = "PARTIAL"
    DEGRADED = "DEGRADED"
    UNAVAILABLE = "UNAVAILABLE"


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("market-context timestamps must be timezone-aware")
    return value.astimezone(UTC)


class ContextConfig(FrozenModel):
    version: str = "market-context-v1"
    sma_short: int = Field(default=20, ge=2)
    sma_long: int = Field(default=50, ge=3)
    volatility_lookback: int = Field(default=20, ge=2)
    atr_lookback: int = Field(default=14, ge=2)
    range_lookback: int = Field(default=20, ge=2)
    volume_lookback: int = Field(default=20, ge=2)
    momentum_lookback: int = Field(default=5, ge=1)
    trend_threshold: Decimal = Decimal("0.001")
    strong_trend_threshold: Decimal = Decimal("0.005")
    momentum_threshold: Decimal = Decimal("0.002")
    volatility_low: Decimal = Decimal("0.001")
    volatility_high: Decimal = Decimal("0.01")
    volatility_extreme: Decimal = Decimal("0.03")
    relative_strength_strong: Decimal = Decimal("0.003")
    relative_strength_very_strong: Decimal = Decimal("0.01")
    leadership_margin: Decimal = Decimal("0.003")
    broad_participation: Decimal = Decimal("0.67")
    narrow_participation: Decimal = Decimal("0.40")
    stablecoin_slight: Decimal = Decimal("0.001")
    stablecoin_depeg_risk: Decimal = Decimal("0.005")
    stablecoin_severe: Decimal = Decimal("0.02")
    stablecoin_source_disagreement: Decimal = Decimal("0.002")
    stablecoin_stale_seconds: int = Field(default=300, ge=30)
    pilot_hours: int = Field(default=48, ge=24, le=168)
    max_workers: int = Field(default=1, ge=1, le=2)

    @property
    def config_fingerprint(self) -> str:
        return fingerprint(self)


class AggregatedCandle(FrozenModel):
    symbol: Symbol
    timeframe: ContextTimeframe
    open_time: datetime
    close_time: datetime
    open: Decimal | None = Field(default=None, gt=0)
    high: Decimal | None = Field(default=None, gt=0)
    low: Decimal | None = Field(default=None, gt=0)
    close: Decimal | None = Field(default=None, gt=0)
    volume: Decimal | None = Field(default=None, ge=0)
    quote_volume: Decimal | None = Field(default=None, ge=0)
    observed_at: datetime | None = None
    status: CandleStatus
    expected_minutes: int = Field(ge=1)
    actual_minutes: int = Field(ge=0)
    source: str
    provenance: ProvenanceMode
    provenance_breakdown: dict[str, int]
    quality_issues: tuple[str, ...] = ()
    evidence_fingerprints: tuple[str, ...] = ()
    fingerprint: str = Field(min_length=64, max_length=64)

    _times = field_validator("open_time", "close_time", "observed_at")(_utc)

    @model_validator(mode="after")
    def valid_contract(self):
        prices = (self.open, self.high, self.low, self.close)
        if self.status is CandleStatus.COMPLETE:
            if any(value is None for value in prices) or self.volume is None:
                raise ValueError("complete aggregate requires OHLCV")
            if self.actual_minutes != self.expected_minutes:
                raise ValueError("complete aggregate requires every minute")
        if all(value is not None for value in prices):
            if self.high < max(self.open, self.close, self.low):
                raise ValueError("aggregate high is invalid")
            if self.low > min(self.open, self.close, self.high):
                raise ValueError("aggregate low is invalid")
        payload = self.model_dump(mode="python", exclude={"fingerprint"})
        if fingerprint(payload) != self.fingerprint:
            raise ValueError("aggregate fingerprint mismatch")
        return self


class TimeframeContext(FrozenModel):
    symbol: Symbol
    timeframe: ContextTimeframe
    as_of: datetime
    candle_open_time: datetime | None = None
    candle_close_time: datetime | None = None
    candle_return: Decimal | None = None
    sma20: Decimal | None = None
    sma50: Decimal | None = None
    ema20: Decimal | None = None
    ema50: Decimal | None = None
    realized_volatility: Decimal | None = None
    atr_normalized: Decimal | None = None
    range_position: Decimal | None = None
    distance_from_sma20: Decimal | None = None
    distance_from_sma50: Decimal | None = None
    volume_relative: Decimal | None = None
    momentum: Decimal | None = None
    trend_state: TrendState
    volatility_state: VolatilityState
    momentum_state: MomentumState
    new_local_high: bool | None = None
    new_local_low: bool | None = None
    valid_candles: int = Field(ge=0)
    required_candles: int = Field(ge=1)
    provenance: tuple[ProvenanceMode, ...] = ()
    quality_issues: tuple[str, ...] = ()
    evidence_fingerprints: tuple[str, ...] = ()
    fingerprint: str = Field(min_length=64, max_length=64)

    _times = field_validator("as_of", "candle_open_time", "candle_close_time")(_utc)

    @model_validator(mode="after")
    def valid_fingerprint(self):
        if fingerprint(self.model_dump(mode="python", exclude={"fingerprint"})) != self.fingerprint:
            raise ValueError("timeframe context fingerprint mismatch")
        return self


class MultiTimeframeSnapshot(FrozenModel):
    symbol: Symbol
    as_of: datetime
    contexts: dict[str, TimeframeContext]
    alignment_state: AlignmentState
    alignment_score: Decimal | None = None
    dominant_direction: TrendState
    dominant_volatility: VolatilityState
    disagreements: tuple[str, ...] = ()
    valid_timeframes: int = Field(ge=0)
    configured_timeframes: int = Field(ge=1)
    quality_issues: tuple[str, ...] = ()
    fingerprint: str = Field(min_length=64, max_length=64)

    _as_of = field_validator("as_of")(_utc)

    @model_validator(mode="after")
    def valid_fingerprint(self):
        if fingerprint(self.model_dump(mode="python", exclude={"fingerprint"})) != self.fingerprint:
            raise ValueError("multi-timeframe fingerprint mismatch")
        return self


class BreadthMetric(FrozenModel):
    timeframe: ContextTimeframe
    positive_symbols: int = Field(ge=0)
    valid_symbols: int = Field(ge=0)
    configured_universe: int = Field(ge=1)
    positive_ratio: Decimal | None = Field(default=None, ge=0, le=1)
    above_sma20: int = Field(ge=0)
    above_sma20_valid: int = Field(ge=0)
    above_sma50: int = Field(ge=0)
    above_sma50_valid: int = Field(ge=0)
    new_local_highs: int = Field(ge=0)
    new_local_lows: int = Field(ge=0)
    median_return: Decimal | None = None
    equal_weight_return: Decimal | None = None
    dispersion: Decimal | None = Field(default=None, ge=0)


class MarketBreadthSnapshot(FrozenModel):
    as_of: datetime
    metrics: dict[str, BreadthMetric]
    configured_universe: int = Field(ge=1)
    quality_issues: tuple[str, ...] = ()
    fingerprint: str = Field(min_length=64, max_length=64)

    _as_of = field_validator("as_of")(_utc)

    @model_validator(mode="after")
    def valid_fingerprint(self):
        if fingerprint(self.model_dump(mode="python", exclude={"fingerprint"})) != self.fingerprint:
            raise ValueError("breadth fingerprint mismatch")
        return self


class RelativeStrength(FrozenModel):
    symbol: Symbol
    timeframe: ContextTimeframe
    as_of: datetime
    asset_return: Decimal | None = None
    btc_relative: Decimal | None = None
    eth_relative: Decimal | None = None
    market_relative: Decimal | None = None
    state: RelativeStrengthState
    quality_issues: tuple[str, ...] = ()

    _as_of = field_validator("as_of")(_utc)


class MarketLeadershipSnapshot(FrozenModel):
    as_of: datetime
    timeframe: ContextTimeframe
    state: LeadershipState
    btc_return: Decimal | None = None
    eth_return: Decimal | None = None
    alt_equal_weight_return: Decimal | None = None
    positive_ratio: Decimal | None = None
    valid_symbols: int = Field(ge=0)
    configured_universe: int = Field(ge=1)
    reason_codes: tuple[str, ...] = ()

    _as_of = field_validator("as_of")(_utc)


class StablecoinObservation(FrozenModel):
    stablecoin: str
    pair: str
    price: Decimal = Field(gt=0)
    event_time: datetime
    observed_at: datetime
    source: str
    provenance: ProvenanceMode
    raw_fingerprint: str = Field(min_length=64, max_length=64)
    fingerprint: str = Field(min_length=64, max_length=64)

    _times = field_validator("event_time", "observed_at")(_utc)

    @model_validator(mode="after")
    def valid_temporal_and_fingerprint(self):
        if self.event_time > self.observed_at:
            raise ValueError("future stablecoin evidence forbidden")
        if fingerprint(self.model_dump(mode="python", exclude={"fingerprint"})) != self.fingerprint:
            raise ValueError("stablecoin observation fingerprint mismatch")
        return self


class StablecoinValue(FrozenModel):
    stablecoin: str
    observed_price_usd: Decimal | None = None
    deviation_from_one: Decimal | None = None
    short_term_volatility: Decimal | None = Field(default=None, ge=0)
    stale: bool
    source_disagreement: bool
    sources: tuple[str, ...] = ()
    provenance: tuple[ProvenanceMode, ...] = ()
    state: StablecoinState
    quality_issues: tuple[str, ...] = ()


class StablecoinHealthSnapshot(FrozenModel):
    as_of: datetime
    values: dict[str, StablecoinValue]
    usdt_usdc: Decimal | None = Field(default=None, gt=0)
    quality_issues: tuple[str, ...] = ()
    fingerprint: str = Field(min_length=64, max_length=64)

    _as_of = field_validator("as_of")(_utc)

    @model_validator(mode="after")
    def valid_fingerprint(self):
        if fingerprint(self.model_dump(mode="python", exclude={"fingerprint"})) != self.fingerprint:
            raise ValueError("stablecoin snapshot fingerprint mismatch")
        return self


class ContextCoverageMetric(FrozenModel):
    symbol: Symbol
    timeframe: ContextTimeframe
    period_start: datetime
    period_end: datetime
    expected_candles: int = Field(ge=0)
    complete_candles: int = Field(ge=0)
    partial_candles: int = Field(ge=0)
    missing_candles: int = Field(ge=0)
    ratio: Decimal | None = Field(default=None, ge=0, le=1)

    _times = field_validator("period_start", "period_end")(_utc)


class ContextHealth(FrozenModel):
    state: ContextHealthState
    affects_financial_readiness: bool = False
    complete_snapshots: int = Field(ge=0)
    configured_symbols: int = Field(ge=1)
    stablecoin_sources_available: int = Field(ge=0)
    warnings: tuple[str, ...] = ()


class MarketContextSnapshot(FrozenModel):
    version: str = "market-context-snapshot-v1"
    as_of: datetime
    config_version: str
    config_fingerprint: str = Field(min_length=64, max_length=64)
    multi_timeframes: dict[str, MultiTimeframeSnapshot]
    breadth: MarketBreadthSnapshot
    relative_strength: tuple[RelativeStrength, ...]
    leadership: MarketLeadershipSnapshot
    stablecoins: StablecoinHealthSnapshot
    quote_adjusted_returns: dict[str, Decimal | None]
    health: ContextHealth
    provenance: tuple[ProvenanceMode, ...]
    quality_issues: tuple[str, ...] = ()
    fingerprint: str = Field(min_length=64, max_length=64)

    _as_of = field_validator("as_of")(_utc)

    @model_validator(mode="after")
    def valid_fingerprint(self):
        if fingerprint(self.model_dump(mode="python", exclude={"fingerprint"})) != self.fingerprint:
            raise ValueError("market-context snapshot fingerprint mismatch")
        return self


class ContextPilotReport(FrozenModel):
    phase: str = "9.3"
    mode: str = "RESEARCH_SHADOW_ONLY"
    started_at: datetime
    completed_at: datetime
    rows_processed: int = Field(ge=0)
    aggregate_candles: tuple[AggregatedCandle, ...]
    snapshot: MarketContextSnapshot
    coverage: tuple[ContextCoverageMetric, ...]
    stablecoin_observations: tuple[StablecoinObservation, ...]
    provider_errors: tuple[str, ...] = ()
    resource: dict[str, Any]
    config: ContextConfig
    config_fingerprint: str = Field(min_length=64, max_length=64)
    report_fingerprint: str = Field(min_length=64, max_length=64)

    _times = field_validator("started_at", "completed_at")(_utc)

    @model_validator(mode="after")
    def valid_report(self):
        if self.config_fingerprint != self.config.config_fingerprint:
            raise ValueError("context config fingerprint mismatch")
        if fingerprint(self.model_dump(mode="python", exclude={"report_fingerprint"})) != self.report_fingerprint:
            raise ValueError("context report fingerprint mismatch")
        return self


def seal(model, **values):
    values["fingerprint"] = fingerprint(values)
    return model.model_validate(values)
