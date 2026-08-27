from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from monster.common.fingerprint import fingerprint
from monster.market.models import Symbol
from monster.universe.models import MarketType, Venue


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class ProvenanceMode(StrEnum):
    LIVE_OBSERVED = "LIVE_OBSERVED"
    BACKFILLED = "BACKFILLED"
    RECONSTRUCTED = "RECONSTRUCTED"


class DerivativesDataType(StrEnum):
    FUNDING = "FUNDING"
    OPEN_INTEREST = "OPEN_INTEREST"
    LIQUIDATION = "LIQUIDATION"
    SPOT_PRICE = "SPOT_PRICE"
    PERPETUAL_PRICE = "PERPETUAL_PRICE"


class FundingRateKind(StrEnum):
    SETTLED = "SETTLED"
    CURRENT_INDICATIVE = "CURRENT_INDICATIVE"


class OpenInterestUnit(StrEnum):
    CONTRACTS = "CONTRACTS"
    BASE_ASSET = "BASE_ASSET"
    QUOTE_NOTIONAL = "QUOTE_NOTIONAL"
    UNKNOWN = "UNKNOWN"


class LiquidationSide(StrEnum):
    LONG = "LONG"
    SHORT = "SHORT"


class PriceKind(StrEnum):
    LAST = "LAST"
    MARK = "MARK"
    INDEX = "INDEX"


class FundingState(StrEnum):
    STRONGLY_NEGATIVE = "STRONGLY_NEGATIVE"
    NEGATIVE = "NEGATIVE"
    NEUTRAL = "NEUTRAL"
    POSITIVE = "POSITIVE"
    STRONGLY_POSITIVE = "STRONGLY_POSITIVE"
    UNKNOWN = "UNKNOWN"


class OIState(StrEnum):
    FALLING = "FALLING"
    STABLE = "STABLE"
    RISING = "RISING"
    RAPIDLY_RISING = "RAPIDLY_RISING"
    UNKNOWN = "UNKNOWN"


class BasisState(StrEnum):
    DISCOUNT = "DISCOUNT"
    NEUTRAL = "NEUTRAL"
    PREMIUM = "PREMIUM"
    EXTREME_PREMIUM = "EXTREME_PREMIUM"
    UNKNOWN = "UNKNOWN"


class LiquidationState(StrEnum):
    LONG_DOMINATED = "LONG_DOMINATED"
    BALANCED = "BALANCED"
    SHORT_DOMINATED = "SHORT_DOMINATED"
    STRESS = "STRESS"
    UNKNOWN = "UNKNOWN"


class LeverageStressState(StrEnum):
    NORMAL = "NORMAL"
    ELEVATED = "ELEVATED"
    HIGH = "HIGH"
    UNKNOWN = "UNKNOWN"


class DerivativesMarketState(StrEnum):
    NORMAL = "NORMAL"
    LEVERAGE_BUILDUP = "LEVERAGE_BUILDUP"
    LONG_CROWDING = "LONG_CROWDING"
    SHORT_CROWDING = "SHORT_CROWDING"
    DELEVERAGING = "DELEVERAGING"
    LIQUIDATION_STRESS = "LIQUIDATION_STRESS"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


class AgreementState(StrEnum):
    CONSISTENT = "CONSISTENT"
    MIXED = "MIXED"
    CONFLICT = "CONFLICT"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


class CoverageClass(StrEnum):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    UNAVAILABLE = "UNAVAILABLE"
    UNKNOWN = "UNKNOWN"


class HealthState(StrEnum):
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    UNAVAILABLE = "UNAVAILABLE"
    PARTIAL = "PARTIAL"


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("derivatives timestamps must be timezone-aware")
    return value.astimezone(UTC)


class InstrumentIdentity(FrozenModel):
    asset_id: str
    canonical_symbol: Symbol
    venue: Venue
    spot_instrument_id: str
    perpetual_instrument_id: str
    spot_venue_symbol: str
    perpetual_venue_symbol: str
    base_asset: str
    quote_asset: str


class Observation(FrozenModel):
    evidence_id: str
    data_type: DerivativesDataType
    venue: Venue
    symbol: Symbol
    instrument_id: str
    event_time: datetime
    exchange_time: datetime | None = None
    observed_at: datetime
    recorded_at: datetime
    provenance: ProvenanceMode
    source: str
    raw_fingerprint: str = Field(min_length=64, max_length=64)
    fingerprint: str = Field(min_length=64, max_length=64)

    _times = field_validator(
        "event_time", "exchange_time", "observed_at", "recorded_at"
    )(_utc)

    @model_validator(mode="after")
    def valid_identity_and_fingerprint(self):
        if self.event_time > self.observed_at:
            raise ValueError("future derivatives event is forbidden")
        if self.observed_at > self.recorded_at:
            raise ValueError("recorded_at precedes observed_at")
        payload = self.model_dump(
            mode="python", exclude={"fingerprint", "evidence_id"}
        )
        if fingerprint(payload) != self.fingerprint:
            raise ValueError("derivatives observation fingerprint mismatch")
        if self.evidence_id != self.fingerprint[:36]:
            raise ValueError("derivatives evidence identity mismatch")
        return self


class FundingObservation(Observation):
    data_type: DerivativesDataType = DerivativesDataType.FUNDING
    funding_rate: Decimal
    funding_time: datetime
    next_funding_time: datetime | None = None
    rate_kind: FundingRateKind

    _funding_times = field_validator("funding_time", "next_funding_time")(_utc)


class OpenInterestObservation(Observation):
    data_type: DerivativesDataType = DerivativesDataType.OPEN_INTEREST
    open_interest: Decimal = Field(ge=0)
    unit: OpenInterestUnit
    notional_value: Decimal | None = Field(default=None, ge=0)
    notional_unit: OpenInterestUnit | None = None
    sampling_interval: timedelta | None = None

    @model_validator(mode="after")
    def explicit_notional_unit(self):
        if (self.notional_value is None) != (self.notional_unit is None):
            raise ValueError("OI notional value and unit must be explicit together")
        return self


class LiquidationObservation(Observation):
    data_type: DerivativesDataType = DerivativesDataType.LIQUIDATION
    liquidation_id: str
    side: LiquidationSide
    quantity: Decimal = Field(gt=0)
    price: Decimal = Field(gt=0)
    notional_estimate: Decimal = Field(gt=0)


class PriceObservation(Observation):
    price: Decimal = Field(gt=0)
    price_kind: PriceKind

    @model_validator(mode="after")
    def price_type(self):
        if self.data_type not in {
            DerivativesDataType.SPOT_PRICE,
            DerivativesDataType.PERPETUAL_PRICE,
        }:
            raise ValueError("invalid price observation type")
        return self


AnyObservation = (
    FundingObservation | OpenInterestObservation | LiquidationObservation | PriceObservation
)


def seal_observation(model, **values):
    draft = model.model_construct(fingerprint="", evidence_id="", **values)
    payload = draft.model_dump(
        mode="python", exclude={"fingerprint", "evidence_id"}
    )
    payload["fingerprint"] = fingerprint(payload)
    payload["evidence_id"] = payload["fingerprint"][:36]
    return model.model_validate(payload)


class DerivativesConfig(FrozenModel):
    version: str = "derivatives-intelligence-v1"
    max_basis_skew_seconds: Decimal = Decimal("10")
    stale_after_seconds: Decimal = Decimal("600")
    funding_positive: Decimal = Decimal("0.00005")
    funding_strong: Decimal = Decimal("0.0005")
    oi_stable_change: Decimal = Decimal("0.002")
    oi_rapid_change_15m: Decimal = Decimal("0.02")
    basis_neutral_pct: Decimal = Decimal("0.05")
    basis_extreme_pct: Decimal = Decimal("0.50")
    liquidation_imbalance: Decimal = Decimal("0.25")
    liquidation_stress_notional: Decimal = Decimal("100000")
    oi_stress_change_60m: Decimal = Decimal("0.05")
    minimum_funding_history: int = Field(default=5, ge=3)
    liquidation_window_minutes: int = Field(default=15, ge=1)
    max_concurrency: int = Field(default=2, ge=1, le=4)
    max_requests: int = Field(default=80, ge=1, le=200)

    @property
    def config_fingerprint(self) -> str:
        return fingerprint(self)


class VenueDerivativesSnapshot(FrozenModel):
    venue: Venue
    instrument: InstrumentIdentity
    as_of: datetime
    funding_rate: Decimal | None = None
    funding_zscore: Decimal | None = None
    funding_state: FundingState
    open_interest: Decimal | None = None
    oi_unit: OpenInterestUnit | None = None
    open_interest_notional: Decimal | None = None
    oi_change_5m: Decimal | None = None
    oi_change_15m: Decimal | None = None
    oi_change_60m: Decimal | None = None
    oi_acceleration: Decimal | None = None
    oi_state: OIState
    futures_price: Decimal | None = None
    spot_price: Decimal | None = None
    basis_abs: Decimal | None = None
    basis_pct: Decimal | None = None
    basis_skew_seconds: Decimal | None = None
    basis_state: BasisState
    liquidation_long_notional: Decimal | None = None
    liquidation_short_notional: Decimal | None = None
    liquidation_imbalance: Decimal | None = None
    liquidation_state: LiquidationState
    leverage_stress: LeverageStressState
    market_state: DerivativesMarketState
    reason_codes: tuple[str, ...]
    provenance: tuple[ProvenanceMode, ...]
    evidence_fingerprints: tuple[str, ...]
    quality_warnings: tuple[str, ...]

    _as_of = field_validator("as_of")(_utc)


class ExchangeAgreement(FrozenModel):
    overall: AgreementState
    funding_consensus: AgreementState
    oi_direction_consensus: AgreementState
    basis_consensus: AgreementState
    disagreements: tuple[str, ...]


class DerivativesSnapshot(FrozenModel):
    snapshot_version: str = "derivatives-snapshot-v1"
    config_version: str
    config_fingerprint: str = Field(min_length=64, max_length=64)
    symbol: Symbol
    as_of: datetime
    venues: dict[str, VenueDerivativesSnapshot]
    agreement: ExchangeAgreement
    market_state: DerivativesMarketState
    coverage: CoverageClass
    quality_warnings: tuple[str, ...]
    snapshot_fingerprint: str = Field(min_length=64, max_length=64)

    _as_of = field_validator("as_of")(_utc)

    @model_validator(mode="after")
    def valid_fingerprint(self):
        payload = self.model_dump(mode="python", exclude={"snapshot_fingerprint"})
        if fingerprint(payload) != self.snapshot_fingerprint:
            raise ValueError("derivatives snapshot fingerprint mismatch")
        return self


class CoverageMetric(FrozenModel):
    venue: Venue
    symbol: Symbol
    data_type: DerivativesDataType
    first_observation: datetime | None = None
    last_observation: datetime | None = None
    expected_observations: int | None = Field(default=None, ge=0)
    actual_observations: int = Field(ge=0)
    live_observations: int = Field(ge=0)
    backfilled_observations: int = Field(ge=0)
    stale_periods: int = Field(default=0, ge=0)
    missing_periods: int | None = Field(default=None, ge=0)
    denominator: str
    coverage_ratio: Decimal | None = Field(default=None, ge=0, le=1)
    classification: CoverageClass
    warnings: tuple[str, ...] = ()

    _times = field_validator("first_observation", "last_observation")(_utc)


class DerivativesHealth(FrozenModel):
    state: HealthState
    affects_financial_readiness: bool = False
    last_observation: datetime | None = None
    observation_count: int = Field(ge=0)
    venues_available: int = Field(ge=0)
    warnings: tuple[str, ...] = ()

    _last = field_validator("last_observation")(_utc)


class DerivativesPilotReport(FrozenModel):
    phase: str = "9.2"
    mode: str = "RESEARCH_SHADOW_ONLY"
    started_at: datetime
    completed_at: datetime
    symbols: tuple[Symbol, ...]
    request_count: int = Field(ge=0)
    provider_errors: tuple[str, ...]
    capabilities: dict[str, dict[str, str]]
    observations: tuple[dict[str, Any], ...]
    snapshots: tuple[DerivativesSnapshot, ...]
    coverage: tuple[CoverageMetric, ...]
    health: DerivativesHealth
    resource: dict[str, Any]
    config: DerivativesConfig
    config_fingerprint: str
    report_fingerprint: str

    _times = field_validator("started_at", "completed_at")(_utc)

    @model_validator(mode="after")
    def valid_report(self):
        if self.config.config_fingerprint != self.config_fingerprint:
            raise ValueError("derivatives config fingerprint mismatch")
        payload = self.model_dump(mode="python", exclude={"report_fingerprint"})
        if fingerprint(payload) != self.report_fingerprint:
            raise ValueError("derivatives pilot report fingerprint mismatch")
        return self
