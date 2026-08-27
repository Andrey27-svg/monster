from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class RuntimeModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class RuntimeState(StrEnum):
    STARTING = "STARTING"
    RECONCILING = "RECONCILING"
    BACKFILLING = "BACKFILLING"
    CATCHING_UP = "CATCHING_UP"
    LIVE = "LIVE"
    DEGRADED = "DEGRADED"
    RECOVERY_REQUIRED = "RECOVERY_REQUIRED"
    RECOVERY_BLOCKED_RESOURCE = "RECOVERY_BLOCKED_RESOURCE"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"


class StartupMode(StrEnum):
    FIRST_START = "FIRST_START"
    CLEAN_RESTART = "CLEAN_RESTART"
    UNCLEAN_RECOVERY = "UNCLEAN_RECOVERY"


class ShutdownType(StrEnum):
    CLEAN = "CLEAN"
    HARD_KILL_DETECTED = "HARD_KILL_DETECTED"
    UNKNOWN = "UNKNOWN"


class ReconciliationStatus(StrEnum):
    NOT_REQUIRED = "NOT_REQUIRED"
    CONSISTENT = "CONSISTENT"
    RECOVERED = "RECOVERED"
    RECOVERABLE = "RECOVERABLE"
    AMBIGUOUS = "AMBIGUOUS"
    CORRUPTED = "CORRUPTED"


class CoverageStatus(StrEnum):
    COMPLETE = "COMPLETE"
    MISSING = "MISSING"
    GAPPED = "GAPPED"
    UNAVAILABLE = "UNAVAILABLE"
    STALE = "STALE"
    NOT_RECOVERABLE = "NOT_RECOVERABLE"


class IngestionMode(StrEnum):
    LIVE_OBSERVED = "LIVE_OBSERVED"
    BACKFILLED = "BACKFILLED"
    RECONSTRUCTED = "RECONSTRUCTED"


class RecoveryActionKind(StrEnum):
    RELEASE_RESERVATION = "RELEASE_RESERVATION"
    FINALIZE_FROM_FILL = "FINALIZE_FROM_FILL"


class RecoveryAction(RuntimeModel):
    action: RecoveryActionKind
    risk_decision_id: str
    command_id: str | None = None
    reason: str

    @property
    def event_key(self) -> str:
        return f"{self.action.value}:{self.risk_decision_id}:{self.command_id or '-'}"


class ReconciliationResult(RuntimeModel):
    status: ReconciliationStatus
    actions: tuple[RecoveryAction, ...] = ()
    conflicts: tuple[str, ...] = ()
    invariant_failures: tuple[str, ...] = ()
    evidence: dict[str, Any] = Field(default_factory=dict)
    started_at: datetime
    completed_at: datetime

    @field_validator("started_at", "completed_at")
    @classmethod
    def utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("runtime timestamps must be timezone-aware")
        return value.astimezone(UTC)


class MarketGap(RuntimeModel):
    venue: str
    symbol: str
    timeframe: str
    source: str
    start_time: datetime
    end_time: datetime
    missing_candles: int = Field(ge=0)
    status: CoverageStatus
    critical: bool = False


class StartupRecoveryPlan(RuntimeModel):
    created_at: datetime
    financial_reconciliation: str
    gaps: tuple[MarketGap, ...] = ()
    estimated_requests: int = Field(ge=0)
    estimated_storage_bytes: int = Field(ge=0)
    historical_orderbook: CoverageStatus = CoverageStatus.NOT_RECOVERABLE
    historical_raw_trades: CoverageStatus = CoverageStatus.NOT_RECOVERABLE
    preflight: str = "SAFE"
    blockers: tuple[str, ...] = ()
    available_memory_bytes: int | None = None
    available_disk_bytes: int | None = None


class BackfillSummary(RuntimeModel):
    status: str = "NOT_STARTED"
    candles_requested: int = 0
    candles_recovered: int = 0
    database_writes: int = 0
    api_requests: int = 0
    retries: int = 0
    rate_limit_events: int = 0
    conflicts: tuple[str, ...] = ()
    gaps_remaining: int = 0
    started_at: datetime | None = None
    completed_at: datetime | None = None
    duration_seconds: float | None = None
    peak_rss_bytes: int | None = None
    disk_delta_bytes: int | None = None


class RuntimeStatus(RuntimeModel):
    runtime_state: RuntimeState
    startup_mode: StartupMode
    session_id: str
    started_at: datetime
    last_heartbeat: datetime
    last_clean_shutdown: bool | None
    reconciliation_status: ReconciliationStatus
    catchup_status: str
    market_gap_summary: dict[str, Any] = Field(default_factory=dict)
    backfill_progress: dict[str, Any] = Field(default_factory=dict)
    live_ready: bool
    new_risk_allowed: bool
    version: str
    config_fingerprint: str
    schema_revision: str | None = None
    warnings: tuple[str, ...] = ()
    metrics: dict[str, Any] = Field(default_factory=dict)


class SourceCursor(RuntimeModel):
    venue: str
    symbol: str
    timeframe: str
    source: str
    last_seen_event: datetime | None = None
    last_successful_poll: datetime | None = None
    last_live_observation: datetime | None = None
    backfill_cursor: datetime | None = None
    coverage_start: datetime | None = None
    coverage_end: datetime | None = None
    coverage_status: CoverageStatus = CoverageStatus.MISSING


class ProvenanceRange(RuntimeModel):
    venue: str
    symbol: str
    timeframe: str
    source: str
    event_start: datetime
    event_end: datetime
    observed_at: datetime
    ingested_at: datetime
    ingestion_mode: IngestionMode
    event_count: int = Field(ge=0)
    source_fingerprint: str
