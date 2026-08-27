from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from monster.features.models import FeatureSnapshot
from monster.market.models import Symbol, Timeframe
from monster.scanner.models import ScanResult


class ReplayMode(StrEnum):
    LIVE = "LIVE"
    REPLAY = "REPLAY"


class HistoricalReplayMode(StrEnum):
    MATERIALIZED = "MATERIALIZED"
    STREAMING_SQL = "STREAMING_SQL"


class PlaybackMode(StrEnum):
    STEP = "STEP"
    FAST = "FAST"


class ReplayStatus(StrEnum):
    CREATED = "CREATED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class ExecutionMode(StrEnum):
    LIVE_REALISTIC_EXECUTION = "LIVE_REALISTIC_EXECUTION"
    HISTORICAL_APPROX_EXECUTION = "HISTORICAL_APPROX_EXECUTION"


class ExecutionAssumptions(BaseModel):
    model_config = ConfigDict(frozen=True)

    model: ExecutionMode = ExecutionMode.HISTORICAL_APPROX_EXECUTION
    price_field: str = "close"
    spread_bps: Decimal = Field(default=Decimal("5"), ge=0, le=1000)
    slippage_bps: Decimal = Field(default=Decimal("5"), ge=0, le=1000)
    fee_bps: Decimal = Field(default=Decimal("10"), ge=0, le=1000)

    @field_validator("price_field")
    @classmethod
    def supported_price_field(cls, value: str) -> str:
        if value not in {"open", "close"}:
            raise ValueError("historical price_field must be 'open' or 'close'")
        return value


class ReplayConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    start_time: datetime
    end_time: datetime
    symbols: tuple[Symbol, ...]
    timeframe: Timeframe = Timeframe.ONE_MINUTE
    step: timedelta = timedelta(minutes=1)
    playback_mode: PlaybackMode = PlaybackMode.STEP
    playback_speed: float = Field(default=0.0, ge=0)
    warmup_candles: int = Field(default=500, ge=61, le=5000)
    starting_balance_rub: Decimal = Field(default=Decimal("1000"), gt=0)
    rub_per_usdt: Decimal = Field(default=Decimal("80"), gt=0)
    seed: int = 0
    config_version: str = "phase4c-v1"
    feature_version: str = "features-v1"
    scanner_version: str = "scanner-v1"
    source: str = "binance_rest_history"
    execution: ExecutionAssumptions = ExecutionAssumptions()

    @field_validator("start_time", "end_time")
    @classmethod
    def normalize_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("replay timestamps must be timezone-aware")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_range(self) -> ReplayConfig:
        if self.start_time >= self.end_time:
            raise ValueError("start_time must be before end_time")
        if any(
            value.second != 0 or value.microsecond != 0
            for value in (self.start_time, self.end_time)
        ):
            raise ValueError("replay bounds must be aligned to whole minutes")
        if (self.end_time - self.start_time) % self.step != timedelta(0):
            raise ValueError("replay range must be divisible by the simulation step")
        if self.step != self.timeframe.duration:
            raise ValueError("MVP replay step must equal the 1m timeframe")
        if not self.symbols or len(set(self.symbols)) != len(self.symbols):
            raise ValueError("replay symbols must be non-empty and unique")
        return self

    @property
    def warmup_start(self) -> datetime:
        return self.start_time - self.timeframe.duration * self.warmup_candles


class DatasetIntegrity(BaseModel):
    model_config = ConfigDict(frozen=True)

    candle_count: int = Field(ge=0)
    evaluation_candle_count: int = Field(ge=0)
    warmup_candle_count: int = Field(ge=0)
    gaps: int = Field(ge=0)
    duplicate_candles: int = Field(ge=0)
    ordering_errors: int = Field(ge=0)
    timezone_errors: int = Field(ge=0)
    timeframe_errors: int = Field(ge=0)
    forming_candles: int = Field(ge=0)
    out_of_bounds: int = Field(ge=0)
    insufficient_warmup_symbols: tuple[Symbol, ...] = ()
    issues: tuple[str, ...] = ()

    @property
    def valid(self) -> bool:
        return not self.issues


class DatasetChunkManifest(BaseModel):
    """Immutable integrity record for one symbol inside one SQL chunk."""

    model_config = ConfigDict(frozen=True)

    symbol: Symbol
    start_time: datetime
    end_time: datetime
    candle_count: int = Field(ge=0)
    fingerprint: str = Field(min_length=64, max_length=64)


class MissingCandleRange(BaseModel):
    model_config = ConfigDict(frozen=True)

    start_time: datetime
    end_time: datetime


class SymbolRangeManifest(BaseModel):
    model_config = ConfigDict(frozen=True)

    symbol: Symbol
    candle_count: int = Field(ge=0)
    expected_candle_count: int = Field(ge=0)
    first_open_time: datetime | None = None
    last_open_time: datetime | None = None
    gaps: int = Field(ge=0)
    duplicate_candles: int = Field(ge=0)
    missing_ranges: tuple[MissingCandleRange, ...] = ()
    ready: bool
    chunks: tuple[DatasetChunkManifest, ...]


class DatasetManifest(BaseModel):
    """Deterministic description of the exact immutable replay input range."""

    model_config = ConfigDict(frozen=True)

    manifest_version: str = "dataset-manifest-v1"
    timeframe: Timeframe
    source: str
    warmup_start: datetime
    start_time: datetime
    end_time: datetime
    canonical_symbols: tuple[Symbol, ...]
    symbols: tuple[SymbolRangeManifest, ...]
    candle_count: int = Field(ge=0)
    aggregate_fingerprint: str = Field(min_length=64, max_length=64)
    manifest_fingerprint: str = Field(min_length=64, max_length=64)


class ReplaySourceCursor(BaseModel):
    model_config = ConfigDict(frozen=True)

    mode: HistoricalReplayMode
    prepared_as_of: datetime
    loaded_chunk_start: datetime | None = None
    loaded_chunk_end: datetime | None = None


class ReplayChunkTelemetry(BaseModel):
    model_config = ConfigDict(frozen=True)

    chunks_loaded: int = Field(ge=0)
    chunks_released: int = Field(ge=0)
    sql_queries: int = Field(ge=0)
    candles_loaded: int = Field(ge=0)
    candle_rows_released: int = Field(ge=0)
    shared_chunk_cache_hits: int = Field(ge=0)
    shared_chunk_cache_entries: int = Field(ge=0)
    resident_candles: int = Field(ge=0)
    peak_resident_candles: int = Field(ge=0)
    current_chunk_start: datetime | None = None
    current_chunk_end: datetime | None = None
    sql_read_seconds: float = Field(default=0.0, ge=0)
    prepare_seconds: float = Field(default=0.0, ge=0)


class HistoricalBackfillProgress(BaseModel):
    model_config = ConfigDict(frozen=True)

    symbol: Symbol
    range_start: datetime
    range_end: datetime
    cursor: datetime
    pages_completed: int = Field(ge=0)
    candles_written: int = Field(ge=0)
    candles_reused: int = Field(ge=0)
    completed: bool = False


class ReplayStep(BaseModel):
    model_config = ConfigDict(frozen=True)

    step_number: int = Field(ge=0)
    current_time: datetime
    features: tuple[FeatureSnapshot, ...]
    scanner: tuple[ScanResult, ...]


class ReplayAccountSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    account_id: str
    starting_balance: Decimal
    cash_balance: Decimal
    equity: Decimal
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    total_fees: Decimal
    open_positions: int = Field(ge=0)
    closed_positions: int = Field(ge=0)


class ReplayMetrics(BaseModel):
    model_config = ConfigDict(frozen=True)

    starting_equity: Decimal
    ending_equity: Decimal
    net_pnl: Decimal
    fees: Decimal
    number_of_trades: int = Field(ge=0)
    win_count: int = Field(ge=0)
    loss_count: int = Field(ge=0)
    max_drawdown: Decimal = Field(ge=0)
    average_win: Decimal
    average_loss: Decimal
    exposure_time: timedelta


class ReplaySessionState(BaseModel):
    model_config = ConfigDict(frozen=True)

    replay_session_id: str
    status: ReplayStatus
    mode: ReplayMode = ReplayMode.REPLAY
    config: ReplayConfig
    dataset_fingerprint: str
    current_time: datetime
    steps_completed: int = Field(ge=0)
    created_at: datetime
    completed_at: datetime | None = None


class ReplayResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    session: ReplaySessionState
    integrity: DatasetIntegrity
    account: ReplayAccountSnapshot
    metrics: ReplayMetrics
    last_step: ReplayStep | None
    top_scanner_observations: tuple[ScanResult, ...] = ()
    simulation_runtime_seconds: float = Field(ge=0)
