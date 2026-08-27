from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class Venue(StrEnum):
    BINANCE = "BINANCE"
    BYBIT = "BYBIT"


class MarketType(StrEnum):
    SPOT = "SPOT"
    PERPETUAL = "PERPETUAL"
    FUTURE = "FUTURE"
    OPTION = "OPTION"


class LifecycleStatus(StrEnum):
    UNKNOWN = "UNKNOWN"
    ANNOUNCED = "ANNOUNCED"
    LISTED = "LISTED"
    TRADING = "TRADING"
    SUSPENDED = "SUSPENDED"
    DELISTING_ANNOUNCED = "DELISTING_ANNOUNCED"
    DELISTED = "DELISTED"
    INACTIVE = "INACTIVE"


class EligibilityState(StrEnum):
    ELIGIBLE = "ELIGIBLE"
    INELIGIBLE = "INELIGIBLE"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    UNKNOWN = "UNKNOWN"


class EvidenceQuality(StrEnum):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    UNKNOWN = "UNKNOWN"
    CONFLICT = "CONFLICT"


class HistoricalCoverage(StrEnum):
    FULL = "FULL"
    PARTIAL = "PARTIAL"
    UNAVAILABLE = "UNAVAILABLE"


class KnowledgeMode(StrEnum):
    KNOWN_AT_TIME = "KNOWN_AT_TIME"
    VALIDATED_HISTORICAL = "VALIDATED_HISTORICAL"


class UniverseSelection(StrEnum):
    SINGLE_VENUE = "SINGLE_VENUE"
    UNION = "UNION"
    INTERSECTION = "INTERSECTION"
    PRIMARY = "PRIMARY"


class ProvenanceMode(StrEnum):
    LIVE_OBSERVED = "LIVE_OBSERVED"
    VALIDATED_EXCHANGE_HISTORY = "VALIDATED_EXCHANGE_HISTORY"
    DETERMINISTIC_FIXTURE = "DETERMINISTIC_FIXTURE"


class SymbolChangeKind(StrEnum):
    INITIAL = "INITIAL"
    RENAME = "RENAME"
    REDENOMINATION = "REDENOMINATION"
    TOKEN_SWAP = "TOKEN_SWAP"
    CONTRACT_MIGRATION = "CONTRACT_MIGRATION"
    CHAIN_MIGRATION = "CHAIN_MIGRATION"


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("universe timestamps must be timezone-aware")
    return value.astimezone(UTC)


class Asset(FrozenModel):
    asset_id: str
    identity_key: str
    canonical_symbol: str
    source_asset_id: str
    identity_quality: EvidenceQuality
    first_known_at: datetime
    created_at: datetime

    _times = field_validator("first_known_at", "created_at")(_utc)


class VenueInstrument(FrozenModel):
    instrument_id: str
    asset_id: str
    venue: Venue
    market_type: MarketType
    venue_symbol: str
    base_asset: str
    quote_asset: str
    source_instrument_id: str
    first_known_at: datetime
    created_at: datetime

    _times = field_validator("first_known_at", "created_at")(_utc)


class InstrumentLifecycleEvent(FrozenModel):
    event_id: str
    instrument_id: str
    status: LifecycleStatus
    effective_at: datetime
    observed_at: datetime
    recorded_at: datetime
    data_available_from: datetime | None = None
    data_available_until: datetime | None = None
    price_history_available: bool | None = None
    volume_history_available: bool | None = None
    candle_history_available: bool | None = None
    critical_gaps: bool | None = None
    minimum_history_satisfied: bool | None = None
    liquidity_evidence_available: bool | None = None
    source: str
    source_event_id: str
    provenance_mode: ProvenanceMode
    quality: EvidenceQuality
    detail: dict[str, Any] = Field(default_factory=dict)
    fingerprint: str

    _times = field_validator(
        "effective_at", "observed_at", "recorded_at",
        "data_available_from", "data_available_until",
    )(_utc)

    @model_validator(mode="after")
    def valid_data_interval(self):
        if (
            self.data_available_from is not None
            and self.data_available_until is not None
            and self.data_available_from > self.data_available_until
        ):
            raise ValueError("data availability interval is reversed")
        return self


class AssetSymbolHistory(FrozenModel):
    symbol_event_id: str
    asset_id: str
    symbol: str
    effective_from: datetime
    effective_until: datetime | None = None
    observed_at: datetime
    recorded_at: datetime
    change_kind: SymbolChangeKind
    source: str
    provenance_mode: ProvenanceMode
    quality: EvidenceQuality
    fingerprint: str

    _times = field_validator(
        "effective_from", "effective_until", "observed_at", "recorded_at"
    )(_utc)


class ProviderInstrument(FrozenModel):
    source_asset_id: str
    source_instrument_id: str
    venue: Venue
    market_type: MarketType
    venue_symbol: str
    base_asset: str
    quote_asset: str
    status: LifecycleStatus
    effective_at: datetime
    observed_at: datetime
    data_available_from: datetime | None = None
    data_available_until: datetime | None = None
    quality: EvidenceQuality = EvidenceQuality.PARTIAL
    source: str
    provenance_mode: ProvenanceMode = ProvenanceMode.LIVE_OBSERVED
    detail: dict[str, Any] = Field(default_factory=dict)

    _times = field_validator(
        "effective_at", "observed_at", "data_available_from", "data_available_until"
    )(_utc)


class ProviderSnapshot(FrozenModel):
    provider: str
    venue: Venue
    market_type: MarketType
    observed_at: datetime
    instruments: tuple[ProviderInstrument, ...] = ()
    coverage: HistoricalCoverage
    warnings: tuple[str, ...] = ()
    request_count: int = Field(default=0, ge=0)

    _observed = field_validator("observed_at")(_utc)


class UniverseItem(FrozenModel):
    asset_id: str
    instrument_id: str
    canonical_symbol: str
    symbol_at_time: str
    base_asset: str
    quote_asset: str
    venue: Venue
    market_type: MarketType
    first_known_at: datetime
    listing_at: datetime | None = None
    trading_start_at: datetime | None = None
    delisting_at: datetime | None = None
    trading_end_at: datetime | None = None
    status_at_time: LifecycleStatus
    data_available_from: datetime | None = None
    data_available_until: datetime | None = None
    eligibility: EligibilityState
    eligibility_reasons: tuple[str, ...]
    source: str
    provenance_mode: ProvenanceMode
    effective_at: datetime
    observed_at: datetime
    recorded_at: datetime
    quality: EvidenceQuality
    evidence_event_ids: tuple[str, ...]


class UniverseSnapshot(FrozenModel):
    as_of: datetime
    generated_at: datetime
    venues: tuple[Venue, ...]
    market_type: MarketType
    selection: UniverseSelection
    knowledge_mode: KnowledgeMode
    quote_asset: str | None = None
    coverage: HistoricalCoverage
    items: tuple[UniverseItem, ...]
    eligible_instrument_ids: tuple[str, ...]
    warnings: tuple[str, ...]
    universe_policy_version: str
    universe_policy_fingerprint: str
    fingerprint: str

    _times = field_validator("as_of", "generated_at")(_utc)


class SurvivorshipAudit(FrozenModel):
    historical_as_of: datetime
    current_as_of: datetime
    assets_known_at_historical_t: int = Field(ge=0)
    assets_still_active_today: int = Field(ge=0)
    assets_later_delisted_or_inactive: int = Field(ge=0)
    assets_with_unknown_future_status: int = Field(ge=0)
    historical_universe_lost_percentage: float | None = Field(default=None, ge=0, le=100)
    missing_metadata_count: int = Field(ge=0)
    historical_snapshot_fingerprint: str
    current_snapshot_fingerprint: str
    coverage: HistoricalCoverage
    warnings: tuple[str, ...] = ()

    _times = field_validator("historical_as_of", "current_as_of")(_utc)
