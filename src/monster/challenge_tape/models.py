from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from monster.features.models import DataQuality, FeatureValues
from monster.market.models import Symbol, Timeframe
from monster.scanner.models import ScanState, ScoreComponents


TAPE_VERSION = "challenge-tape-v1"
SCHEMA_VERSION = "challenge-tape-row-v1"
ELIGIBILITY_CONTRACT_VERSION = "baseline-entry-observation-v1"


class ChallengeTapeRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    sequence: int = Field(ge=1)
    as_of: datetime
    symbol: Symbol
    timeframe: Timeframe
    candle_open_time: datetime
    candle_close_time: datetime
    open: Decimal = Field(gt=0)
    high: Decimal = Field(gt=0)
    low: Decimal = Field(gt=0)
    close: Decimal = Field(gt=0)
    volume: Decimal = Field(ge=0)
    quote_volume: Decimal | None = Field(default=None, ge=0)
    number_of_trades: int | None = Field(default=None, ge=0)
    source: str
    feature_state: str
    feature_ready: bool
    feature_readiness_reasons: tuple[str, ...]
    data_quality: DataQuality
    features: FeatureValues | None
    scanner_state: ScanState
    opportunity_score: float | None
    scanner_reasons: tuple[str, ...]
    scanner_components: ScoreComponents | None
    scanner_ready: bool
    blind_market_eligible: bool
    scanner_conditioned_eligible: bool
    baseline_entry_eligible: bool
    baseline_action: str
    eligibility_reasons: tuple[str, ...]

    @field_validator("as_of", "candle_open_time", "candle_close_time")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Challenge Tape timestamps must be timezone-aware")
        return value.astimezone(UTC)


class ChallengeTapeManifest(BaseModel):
    model_config = ConfigDict(frozen=True)

    tape_version: str = TAPE_VERSION
    schema_version: str = SCHEMA_VERSION
    eligibility_contract_version: str = ELIGIBILITY_CONTRACT_VERSION
    source_identity: str
    start_time: datetime
    end_time: datetime
    symbols: tuple[Symbol, ...]
    timeframe: Timeframe
    row_count: int = Field(ge=0)
    per_symbol_row_counts: dict[str, int]
    source_candle_count: int = Field(ge=0)
    feature_ready_count: int = Field(ge=0)
    scanner_ready_count: int = Field(ge=0)
    baseline_entry_eligible_count: int = Field(ge=0)
    invalid_missing_count: int = Field(ge=0)
    dataset_fingerprint: str = Field(min_length=64, max_length=64)
    feature_config_fingerprint: str = Field(min_length=64, max_length=64)
    scanner_config_fingerprint: str = Field(min_length=64, max_length=64)
    eligibility_contract_fingerprint: str = Field(min_length=64, max_length=64)
    canonical_schema_fingerprint: str = Field(min_length=64, max_length=64)
    tape_content_fingerprint: str = Field(min_length=64, max_length=64)
    scientific_manifest_fingerprint: str = Field(min_length=64, max_length=64)
    non_scientific_metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("start_time", "end_time")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Challenge Tape period must be timezone-aware")
        return value.astimezone(UTC)

    def scientific_payload(self) -> dict[str, Any]:
        return self.model_dump(
            mode="python",
            exclude={"scientific_manifest_fingerprint", "non_scientific_metadata"},
        )


class ChallengeTapeSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    total_rows: int
    symbol_count: int
    symbols: tuple[Symbol, ...]
    first_timestamp: datetime | None
    last_timestamp: datetime | None
    rows_per_symbol: dict[str, int]
    source_candle_count: int
    feature_ready: dict[str, int | str]
    scanner_ready: dict[str, int | str]
    baseline_entry_eligible: dict[str, int | str]
    invalid_missing: dict[str, int | str]
    tape_fingerprint: str
