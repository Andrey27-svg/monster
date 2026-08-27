from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, JSON, LargeBinary, Numeric, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from monster.storage.database import Base


class OHLCVCandle(Base):
    __tablename__ = "ohlcv_candles"
    __table_args__ = (
        UniqueConstraint(
            "symbol",
            "timeframe",
            "open_time",
            "source",
            name="uq_ohlcv_identity",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(20), index=True)
    timeframe: Mapped[str] = mapped_column(String(10), index=True)
    open_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    close_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    open: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    high: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    low: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    close: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    volume: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    quote_volume: Mapped[Decimal | None] = mapped_column(Numeric(38, 18), nullable=True)
    number_of_trades: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_closed: Mapped[bool] = mapped_column(Boolean, nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(30), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class CrossExchangeObservationRow(Base):
    __tablename__ = "cross_exchange_observations"
    __table_args__ = (
        Index("ix_cross_exchange_observations_symbol_as_of", "symbol", "as_of"),
    )

    snapshot_fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    snapshot_version: Mapped[str] = mapped_column(String(40), nullable=False)
    config_version: Mapped[str] = mapped_column(String(40), nullable=False)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consensus_state: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    anomaly_state: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    source_fingerprints: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False)
    compression: Mapped[str] = mapped_column(String(20), nullable=False)
    payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    uncompressed_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class RegimeShockObservationRow(Base):
    __tablename__ = "regime_shock_observations"
    __table_args__ = (
        Index("ix_regime_shock_observations_as_of", "as_of"),
        Index("ix_regime_shock_observations_states", "regime_state", "shock_state"),
    )

    observation_fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    regime_version: Mapped[str] = mapped_column(String(40), nullable=False)
    shock_version: Mapped[str] = mapped_column(String(40), nullable=False)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    regime_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    shock_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    regime_state: Mapped[str] = mapped_column(String(40), nullable=False)
    shock_state: Mapped[str] = mapped_column(String(40), nullable=False)
    dataset_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    manifest_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    compression: Mapped[str] = mapped_column(String(20), nullable=False)
    payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    uncompressed_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class StressAuditRow(Base):
    __tablename__ = "stress_adversarial_audits"
    __table_args__ = (
        Index("ix_stress_audits_scenario", "scenario_id", "created_at"),
        Index("ix_stress_audits_status_severity", "status", "severity"),
    )

    result_fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    scenario_id: Mapped[str] = mapped_column(String(100), nullable=False)
    scenario_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    severity: Mapped[str] = mapped_column(String(20), nullable=False)
    violation_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    fix_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    compression: Mapped[str] = mapped_column(String(20), nullable=False)
    payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    uncompressed_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class RuntimeSessionRow(Base):
    __tablename__ = "runtime_sessions"

    session_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    last_heartbeat: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    clean_shutdown: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    shutdown_type: Mapped[str] = mapped_column(String(30), nullable=False)
    startup_mode: Mapped[str] = mapped_column(String(30), nullable=False)
    runtime_state: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    reconciliation_status: Mapped[str] = mapped_column(String(30), nullable=False)
    catchup_status: Mapped[str] = mapped_column(String(30), nullable=False)
    market_gap_summary: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    backfill_summary: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    version: Mapped[str] = mapped_column(String(40), nullable=False)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    schema_revision: Mapped[str | None] = mapped_column(String(40), nullable=True)


class RuntimeTransitionEventRow(Base):
    __tablename__ = "runtime_transition_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("runtime_sessions.session_id"), nullable=False, index=True)
    state: Mapped[str] = mapped_column(String(40), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    detail: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class RuntimeRecoveryEventRow(Base):
    __tablename__ = "runtime_recovery_events"

    event_key: Mapped[str] = mapped_column(String(240), primary_key=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("runtime_sessions.session_id"), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    risk_decision_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    command_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    detail: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ResearchTimeframeCandleRow(Base):
    __tablename__ = "research_timeframe_candles"
    fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    timeframe: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    open_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    close_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    provenance: Mapped[str] = mapped_column(String(30), nullable=False)
    compression: Mapped[str] = mapped_column(String(20), nullable=False)
    payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    uncompressed_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class ResearchMarketSnapshotRow(Base):
    __tablename__ = "research_market_snapshots"
    snapshot_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    state: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    builder_version: Mapped[str] = mapped_column(String(80), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    compression: Mapped[str] = mapped_column(String(20), nullable=False)
    payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    uncompressed_bytes: Mapped[int] = mapped_column(Integer, nullable=False)


class ResearchSymbolSnapshotRow(Base):
    __tablename__ = "research_symbol_snapshots"
    snapshot_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    market_snapshot_id: Mapped[str] = mapped_column(ForeignKey("research_market_snapshots.snapshot_id"), nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    state: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    knowledge_mode: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    coverage_flags: Mapped[dict[str, bool]] = mapped_column(JSON, nullable=False)
    quality_flags: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    provenance_breakdown: Mapped[dict[str, int]] = mapped_column(JSON, nullable=False)
    builder_version: Mapped[str] = mapped_column(String(80), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    compression: Mapped[str] = mapped_column(String(20), nullable=False)
    payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    uncompressed_bytes: Mapped[int] = mapped_column(Integer, nullable=False)


Index("ix_research_symbol_snapshots_symbol_as_of", ResearchSymbolSnapshotRow.symbol, ResearchSymbolSnapshotRow.as_of)


class ResearchCollectorEventRow(Base):
    __tablename__ = "research_collector_events"
    event_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    compression: Mapped[str] = mapped_column(String(20), nullable=False)
    payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    uncompressed_bytes: Mapped[int] = mapped_column(Integer, nullable=False)


class RuntimeSourceCursorRow(Base):
    __tablename__ = "runtime_source_cursors"
    __table_args__ = (
        UniqueConstraint("venue", "symbol", "timeframe", "source", name="uq_runtime_source_cursor"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    venue: Mapped[str] = mapped_column(String(30), nullable=False)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(10), nullable=False)
    source: Mapped[str] = mapped_column(String(40), nullable=False)
    last_seen_event: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_successful_poll: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_live_observation: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    backfill_cursor: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    coverage_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    coverage_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    coverage_status: Mapped[str] = mapped_column(String(30), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class MarketProvenanceRangeRow(Base):
    __tablename__ = "market_provenance_ranges"

    source_fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    venue: Mapped[str] = mapped_column(String(30), nullable=False)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    timeframe: Mapped[str] = mapped_column(String(10), nullable=False)
    source: Mapped[str] = mapped_column(String(40), nullable=False)
    event_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    event_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ingestion_mode: Mapped[str] = mapped_column(String(30), nullable=False)
    event_count: Mapped[int] = mapped_column(Integer, nullable=False)


class PaperAccountRow(Base):
    __tablename__ = "paper_accounts"

    account_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    starting_balance: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    cash_balance: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    reserved_balance: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    realized_pnl: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    total_fees: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class PaperPositionRow(Base):
    __tablename__ = "paper_positions"

    position_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    account_id: Mapped[str] = mapped_column(
        ForeignKey("paper_accounts.account_id"), nullable=False, index=True
    )
    thesis_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    average_entry_price: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    initial_notional: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    current_notional: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    realized_pnl: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    fees_paid: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PaperTransactionRow(Base):
    __tablename__ = "paper_transactions"

    transaction_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    command_id: Mapped[str] = mapped_column(String(100), nullable=False, unique=True, index=True)
    account_id: Mapped[str] = mapped_column(
        ForeignKey("paper_accounts.account_id"), nullable=False, index=True
    )
    position_id: Mapped[str | None] = mapped_column(
        ForeignKey("paper_positions.position_id"), nullable=True, index=True
    )
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False)
    market_price_usdt: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    execution_price_usdt: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    rub_per_usdt: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    requested_notional_rub: Mapped[Decimal | None] = mapped_column(Numeric(38, 18), nullable=True)
    requested_fraction: Mapped[Decimal | None] = mapped_column(Numeric(38, 18), nullable=True)
    spread_cost_rub: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    slippage_cost_rub: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    fee_rub: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    balance_before: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    balance_after: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    realized_pnl_rub: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    execution_data_source: Mapped[str] = mapped_column(String(50), nullable=False)
    execution_snapshot_timestamp: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    best_bid: Mapped[Decimal | None] = mapped_column(Numeric(38, 18), nullable=True)
    best_ask: Mapped[Decimal | None] = mapped_column(Numeric(38, 18), nullable=True)
    spread: Mapped[Decimal | None] = mapped_column(Numeric(38, 18), nullable=True)
    requested_quantity: Mapped[Decimal | None] = mapped_column(Numeric(38, 18), nullable=True)
    filled_quantity: Mapped[Decimal | None] = mapped_column(Numeric(38, 18), nullable=True)
    vwap: Mapped[Decimal | None] = mapped_column(Numeric(38, 18), nullable=True)
    worst_price: Mapped[Decimal | None] = mapped_column(Numeric(38, 18), nullable=True)
    consumed_levels: Mapped[int] = mapped_column(Integer, nullable=False)
    bid_ask_spread_cost_rub: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    depth_slippage_cost_rub: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    adverse_buffer_cost_rub: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    fill_status: Mapped[str] = mapped_column(String(20), nullable=False)
    unfilled_quantity: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    fallback_used: Mapped[bool] = mapped_column(Boolean, nullable=False)


class ReplaySessionRow(Base):
    __tablename__ = "replay_sessions"

    replay_session_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    current_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    symbols: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    config: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    config_version: Mapped[str] = mapped_column(String(50), nullable=False)
    feature_version: Mapped[str] = mapped_column(String(50), nullable=False)
    scanner_version: Mapped[str] = mapped_column(String(50), nullable=False)
    execution_assumptions: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    seed: Mapped[int] = mapped_column(BigInteger, nullable=False)
    dataset_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    playback_speed: Mapped[float] = mapped_column(Float, nullable=False)
    steps_completed: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RiskAccountStateRow(Base):
    __tablename__ = "risk_account_states"

    account_id: Mapped[str] = mapped_column(
        ForeignKey("paper_accounts.account_id"), primary_key=True
    )
    high_water_mark: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    risk_day: Mapped[date] = mapped_column(Date, nullable=False)
    risk_day_start_equity: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class RiskDecisionRow(Base):
    __tablename__ = "risk_decisions"
    __table_args__ = (
        UniqueConstraint("account_id", "intent_id", name="uq_risk_account_intent"),
    )

    risk_decision_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    intent_id: Mapped[str] = mapped_column(String(100), nullable=False)
    thesis_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    account_id: Mapped[str] = mapped_column(
        ForeignKey("paper_accounts.account_id"), nullable=False, index=True
    )
    symbol: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    direction: Mapped[str] = mapped_column(String(10), nullable=False)
    requested_action: Mapped[str] = mapped_column(String(20), nullable=False)
    entry_reference_price: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    stop_price: Mapped[Decimal | None] = mapped_column(Numeric(38, 18), nullable=True)
    target_price: Mapped[Decimal | None] = mapped_column(Numeric(38, 18), nullable=True)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(38, 18), nullable=True)
    horizon: Mapped[str | None] = mapped_column(String(100), nullable=True)
    intent_created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decision_status: Mapped[str] = mapped_column(String(20), nullable=False)
    reservation_status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    requested_notional_rub: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    approved_notional_rub: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    allowed_loss_rub: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    approved_risk_rub: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    calculated_position_size: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    reason_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    violated_limits: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    policy_state: Mapped[str] = mapped_column(String(20), nullable=False)
    policy_version: Mapped[str] = mapped_column(String(50), nullable=False)
    account_equity_at_decision: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    exposure_snapshot: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    paper_command_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    paper_transaction_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    position_id: Mapped[str | None] = mapped_column(
        ForeignKey("paper_positions.position_id"), nullable=True, index=True
    )
    failure_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class DecisionAuditRow(Base):
    __tablename__ = "decision_audits"
    __table_args__ = (
        Index(
            "ix_decision_audits_compact_history",
            "account_id",
            "as_of",
            "symbol",
        ),
    )

    decision_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    account_id: Mapped[str] = mapped_column(
        ForeignKey("paper_accounts.account_id"), primary_key=True, index=True
    )
    symbol: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    confidence: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    thesis_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    reason_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    decision_version: Mapped[str] = mapped_column(String(50), nullable=False)
    input_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    decision_payload: Mapped[dict[str, object] | None] = mapped_column(
        JSON(none_as_null=True), nullable=True
    )
    audit_schema_version: Mapped[str] = mapped_column(
        String(30), nullable=False, default="legacy-v1", server_default="legacy-v1"
    )
    policy_payload_fingerprint: Mapped[str | None] = mapped_column(
        ForeignKey("decision_audit_payloads.payload_fingerprint"), nullable=True
    )
    market_payload_fingerprint: Mapped[str | None] = mapped_column(
        ForeignKey("decision_audit_payloads.payload_fingerprint"), nullable=True
    )
    feature_snapshot_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    scanner_snapshot_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    context_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    context_payload: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    invalidation: Mapped[str | None] = mapped_column(String(200), nullable=True)
    stop_reference: Mapped[Decimal | None] = mapped_column(Numeric(38, 18), nullable=True)
    take_profit_reference: Mapped[Decimal | None] = mapped_column(
        Numeric(38, 18), nullable=True
    )
    max_holding_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    integrity_state: Mapped[str] = mapped_column(
        String(20), nullable=False, default="VALID", server_default="VALID"
    )
    risk_decision_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    risk_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    approved_notional_rub: Mapped[Decimal | None] = mapped_column(
        Numeric(38, 18), nullable=True
    )
    paper_transaction_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    position_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    execution_status: Mapped[str] = mapped_column(String(30), nullable=False)
    execution_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class DecisionThesisRow(Base):
    __tablename__ = "decision_theses"
    __table_args__ = (
        UniqueConstraint(
            "account_id",
            "originating_decision_id",
            name="uq_decision_thesis_origin",
        ),
    )

    thesis_id: Mapped[str] = mapped_column(String(100), primary_key=True, index=True)
    account_id: Mapped[str] = mapped_column(
        ForeignKey("paper_accounts.account_id"), primary_key=True, index=True
    )
    symbol: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decision_version: Mapped[str] = mapped_column(String(50), nullable=False)
    originating_decision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    thesis_payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class DecisionAuditPayloadRow(Base):
    __tablename__ = "decision_audit_payloads"

    payload_fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    payload_type: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    schema_version: Mapped[str] = mapped_column(String(30), nullable=False)
    compression: Mapped[str] = mapped_column(String(20), nullable=False)
    payload_bytes: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    uncompressed_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class DecisionAuditContextRow(Base):
    __tablename__ = "decision_audit_contexts"

    account_id: Mapped[str] = mapped_column(
        ForeignKey("paper_accounts.account_id"), primary_key=True
    )
    experiment_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    run_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    member_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    strategy_config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    dataset_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    dataset_manifest_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    policy_payload_fingerprint: Mapped[str] = mapped_column(
        ForeignKey("decision_audit_payloads.payload_fingerprint"), nullable=False
    )
    context_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class DecisionAuditOutcomeRow(Base):
    __tablename__ = "decision_audit_outcomes"

    decision_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    account_id: Mapped[str] = mapped_column(String(36), primary_key=True, index=True)
    risk_decision_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    risk_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    approved_notional_rub: Mapped[Decimal | None] = mapped_column(
        Numeric(38, 18), nullable=True
    )
    paper_transaction_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    position_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    execution_status: Mapped[str] = mapped_column(String(30), nullable=False)
    execution_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    outcome_payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    outcome_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class DecisionAuditCorrectionRow(Base):
    __tablename__ = "decision_audit_corrections"

    correction_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    decision_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    account_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    supersedes_correction_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    correction_payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    correction_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ExperimentRow(Base):
    __tablename__ = "experiments"

    experiment_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    experiment_version: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    strategy_id: Mapped[str] = mapped_column(String(100), nullable=False)
    strategy_version: Mapped[str] = mapped_column(String(50), nullable=False)
    strategy_config_fingerprint: Mapped[str] = mapped_column(
        String(64), nullable=False, index=True
    )
    dataset_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    spec_payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    resource_policy: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    checkpoint_payload: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    aggregate_payload: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    result_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    failure: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ExperimentRunRow(Base):
    __tablename__ = "experiment_runs"

    run_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    experiment_id: Mapped[str] = mapped_column(
        ForeignKey("experiments.experiment_id"), nullable=False, index=True
    )
    monster_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    period_id: Mapped[str] = mapped_column(String(100), nullable=False)
    evaluation_role: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    dataset_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    replay_session_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    result_payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    gate_diagnostics: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    resource_observation: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    result_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    failure: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ExperimentRunProgressRow(Base):
    __tablename__ = "experiment_run_progress"

    run_id: Mapped[str] = mapped_column(
        ForeignKey("experiment_runs.run_id"), primary_key=True
    )
    experiment_id: Mapped[str] = mapped_column(
        ForeignKey("experiments.experiment_id"), nullable=False, index=True
    )
    state: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    current_simulation_time: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    total_steps: Mapped[int] = mapped_column(Integer, nullable=False)
    completed_steps: Mapped[int] = mapped_column(Integer, nullable=False)
    progress_payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    checkpoint_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PopulationMemberRow(Base):
    __tablename__ = "population_members"

    experiment_id: Mapped[str] = mapped_column(
        ForeignKey("experiments.experiment_id"), primary_key=True
    )
    monster_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    population_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    strategy_id: Mapped[str] = mapped_column(String(100), nullable=False)
    strategy_version: Mapped[str] = mapped_column(String(50), nullable=False)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    member_payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ExperimentMetricRow(Base):
    __tablename__ = "experiment_metrics"

    run_id: Mapped[str] = mapped_column(
        ForeignKey("experiment_runs.run_id"), primary_key=True
    )
    experiment_id: Mapped[str] = mapped_column(
        ForeignKey("experiments.experiment_id"), nullable=False, index=True
    )
    metrics_payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    controls_payload: Mapped[list[dict[str, object]]] = mapped_column(JSON, nullable=False)


class ExperimentIntegrityEventRow(Base):
    __tablename__ = "experiment_integrity_events"

    event_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    experiment_id: Mapped[str] = mapped_column(
        ForeignKey("experiments.experiment_id"), nullable=False, index=True
    )
    run_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    monster_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    details: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


# Phase 8.0 external intelligence. Immutable evidence tables keep one canonical
# model payload plus small query projections; cursors/health are operational read models.
class ExternalSourceRow(Base):
    __tablename__ = "external_sources"

    source_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    source_type: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    canonical_domain: Mapped[str] = mapped_column(String(255), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, index=True)
    priority: Mapped[int] = mapped_column(Integer, nullable=False)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ExternalSourceCursorRow(Base):
    __tablename__ = "external_source_cursors"

    source_id: Mapped[str] = mapped_column(ForeignKey("external_sources.source_id"), primary_key=True)
    last_seen_document: Mapped[str | None] = mapped_column(String(500), nullable=True)
    last_successful_poll: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_live_observation: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    coverage_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    coverage_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    backfill_status: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    health: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class ExternalDocumentRow(Base):
    __tablename__ = "external_documents"
    __table_args__ = (
        UniqueConstraint("identity_fingerprint", "content_hash", name="uq_external_document_version"),
        Index("ix_external_documents_source_published", "source_id", "published_at"),
        Index("ix_external_documents_first_seen", "first_seen_at"),
    )

    document_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("external_sources.source_id"), nullable=False, index=True)
    identity_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    canonical_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ingestion_mode: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ExternalDocumentObservationRow(Base):
    __tablename__ = "external_document_observations"

    observation_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("external_documents.document_id"), nullable=False, index=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("external_sources.source_id"), nullable=False, index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    ingestion_mode: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ExternalContentClusterRow(Base):
    __tablename__ = "external_content_clusters"

    cluster_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ExternalClusterMembershipRow(Base):
    __tablename__ = "external_cluster_memberships"

    cluster_id: Mapped[str] = mapped_column(ForeignKey("external_content_clusters.cluster_id"), primary_key=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("external_documents.document_id"), primary_key=True)
    independence_group: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ExternalDocumentRelationRow(Base):
    __tablename__ = "external_document_relations"

    relation_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    from_document_id: Mapped[str] = mapped_column(ForeignKey("external_documents.document_id"), nullable=False, index=True)
    to_document_id: Mapped[str] = mapped_column(ForeignKey("external_documents.document_id"), nullable=False, index=True)
    relation_type: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ExternalClaimCandidateRow(Base):
    __tablename__ = "external_claim_candidates"

    claim_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("external_documents.document_id"), nullable=False, index=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("external_sources.source_id"), nullable=False, index=True)
    claim_category: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ExternalClaimOutcomeRow(Base):
    __tablename__ = "external_claim_outcomes"

    outcome_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    claim_id: Mapped[str] = mapped_column(ForeignKey("external_claim_candidates.claim_id"), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    resolved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ExternalEventRow(Base):
    __tablename__ = "external_events"
    __table_args__ = (Index("ix_external_events_type_seen", "event_type", "first_seen_by_monster"),)

    event_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    event_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    first_known_publication_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_seen_by_monster: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    initial_status: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ExternalEventStatusRow(Base):
    __tablename__ = "external_event_statuses"

    status_observation_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    event_id: Mapped[str] = mapped_column(ForeignKey("external_events.event_id"), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ExternalReliabilityProfileRow(Base):
    __tablename__ = "external_reliability_profiles"

    profile_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("external_sources.source_id"), nullable=False, index=True)
    claim_category: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    sample_size: Mapped[int] = mapped_column(Integer, nullable=False)
    calculated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ExternalCollectorHealthRow(Base):
    __tablename__ = "external_collector_health"

    source_id: Mapped[str] = mapped_column(ForeignKey("external_sources.source_id"), primary_key=True)
    state: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ExternalAuditEventRow(Base):
    __tablename__ = "external_audit_events"

    audit_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    source_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    object_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class TradeAutopsyRow(Base):
    __tablename__ = "trade_autopsies"
    __table_args__ = (
        Index("ix_trade_autopsies_trade_mode", "trade_id", "analysis_mode"),
        Index("ix_trade_autopsies_symbol_entry", "symbol", "entry_time"),
    )

    autopsy_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    logical_autopsy_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    previous_revision_id: Mapped[str | None] = mapped_column(ForeignKey("trade_autopsies.autopsy_id"), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    trade_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    account_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    entry_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    exit_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    analysis_mode: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    process_quality: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    outcome_quality: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    primary_attribution: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    evidence_strength: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    state: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    protocol_version: Mapped[str] = mapped_column(String(50), nullable=False)
    result_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    compression: Mapped[str] = mapped_column(String(30), nullable=False)
    payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    uncompressed_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ExperienceRecordRow(Base):
    __tablename__ = "experience_records"

    experience_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    autopsy_id: Mapped[str] = mapped_column(ForeignKey("trade_autopsies.autopsy_id"), nullable=False, unique=True)
    trade_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    process_quality: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    outcome_quality: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    primary_attribution: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    evidence_strength: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    market_regime_at_entry: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    shock_at_entry: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    labels: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    compression: Mapped[str] = mapped_column(String(30), nullable=False)
    payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    uncompressed_bytes: Mapped[int] = mapped_column(Integer, nullable=False)


class AutopsyAuditEventRow(Base):
    __tablename__ = "autopsy_audit_events"

    audit_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    autopsy_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ForwardExperimentRow(Base):
    __tablename__ = "forward_experiments"

    experiment_revision_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    experiment_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    previous_revision_id: Mapped[str | None] = mapped_column(ForeignKey("forward_experiments.experiment_revision_id"), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    state: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    account_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    cohort_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    sealed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    compression: Mapped[str] = mapped_column(String(30), nullable=False)
    payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    uncompressed_bytes: Mapped[int] = mapped_column(Integer, nullable=False)


class ForwardTradeEnrollmentRow(Base):
    __tablename__ = "forward_trade_enrollments"

    enrollment_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    experiment_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    experiment_revision_id: Mapped[str] = mapped_column(ForeignKey("forward_experiments.experiment_revision_id"), nullable=False)
    cohort_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    candidate_id: Mapped[str] = mapped_column(String(36), nullable=False)
    trade_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    account_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    entry_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    eligible: Mapped[bool] = mapped_column(Boolean, nullable=False, index=True)
    exclusion_reason: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    compression: Mapped[str] = mapped_column(String(30), nullable=False)
    payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    uncompressed_bytes: Mapped[int] = mapped_column(Integer, nullable=False)


class ForwardTradeResultRow(Base):
    __tablename__ = "forward_trade_results"

    result_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    enrollment_id: Mapped[str] = mapped_column(ForeignKey("forward_trade_enrollments.enrollment_id"), nullable=False, unique=True)
    experiment_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    trade_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    exit_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    gross_pnl_rub: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    fees_rub: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    net_pnl_rub: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    compression: Mapped[str] = mapped_column(String(30), nullable=False)
    payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    uncompressed_bytes: Mapped[int] = mapped_column(Integer, nullable=False)


class ForwardAutopsyLinkRow(Base):
    __tablename__ = "forward_autopsy_links"

    link_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    enrollment_id: Mapped[str] = mapped_column(ForeignKey("forward_trade_enrollments.enrollment_id"), nullable=False, index=True)
    trade_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    state: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    analysis_mode: Mapped[str] = mapped_column(String(40), nullable=False)
    autopsy_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    experience_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ForwardMilestoneRow(Base):
    __tablename__ = "forward_milestones"
    __table_args__ = (UniqueConstraint("experiment_id", "completed_trades", name="uq_forward_milestone"),)

    milestone_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    experiment_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    completed_trades: Mapped[int] = mapped_column(Integer, nullable=False)
    reached_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    report_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ForwardAuditEventRow(Base):
    __tablename__ = "forward_audit_events"

    audit_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    experiment_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    object_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class AgentResearchRunRow(Base):
    __tablename__ = "agent_research_runs"

    run_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    subject_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    subject_id: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    analysis_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    analysis_mode: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    knowledge_mode: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    bundle_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    provider_config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    compression: Mapped[str] = mapped_column(String(30), nullable=False)
    payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    uncompressed_bytes: Mapped[int] = mapped_column(Integer, nullable=False)


class AgentOpinionRow(Base):
    __tablename__ = "agent_opinions"
    __table_args__ = (UniqueConstraint("run_id", "agent_role", name="uq_agent_opinion_role"),)

    opinion_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    agent_role: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    strength: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    input_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    output_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    compression: Mapped[str] = mapped_column(String(30), nullable=False)
    payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    uncompressed_bytes: Mapped[int] = mapped_column(Integer, nullable=False)


class AgentConclusionRow(Base):
    __tablename__ = "agent_conclusions"
    __table_args__ = (UniqueConstraint("run_id"),)

    conclusion_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    overall_state: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    evidence_strength: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    compression: Mapped[str] = mapped_column(String(30), nullable=False)
    payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    uncompressed_bytes: Mapped[int] = mapped_column(Integer, nullable=False)


class AgentAuditEventRow(Base):
    __tablename__ = "agent_audit_events"

    audit_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    object_id: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class UniverseAssetRow(Base):
    __tablename__ = "universe_assets"

    asset_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    identity_key: Mapped[str] = mapped_column(String(180), nullable=False, unique=True)
    canonical_symbol: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    first_known_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class UniverseVenueInstrumentRow(Base):
    __tablename__ = "universe_venue_instruments"
    __table_args__ = (UniqueConstraint("venue", "source_instrument_id", name="uq_universe_venue_source_instrument"),)

    instrument_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    asset_id: Mapped[str] = mapped_column(ForeignKey("universe_assets.asset_id"), nullable=False, index=True)
    venue: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    market_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    venue_symbol: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    quote_asset: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    source_instrument_id: Mapped[str] = mapped_column(String(180), nullable=False)
    first_known_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class UniverseLifecycleEventRow(Base):
    __tablename__ = "universe_lifecycle_events"
    __table_args__ = (
        Index("ix_universe_lifecycle_point_in_time", "instrument_id", "effective_at", "observed_at", "recorded_at"),
    )

    event_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("universe_venue_instruments.instrument_id"), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class UniverseSymbolHistoryRow(Base):
    __tablename__ = "universe_symbol_history"
    __table_args__ = (
        Index("ix_universe_symbol_point_in_time", "asset_id", "effective_from", "observed_at", "recorded_at"),
    )

    symbol_event_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    asset_id: Mapped[str] = mapped_column(ForeignKey("universe_assets.asset_id"), nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ResearchIntelligenceEvidenceRow(Base):
    """Compact append-only normalized evidence; never raw blockchain payloads."""

    __tablename__ = "research_intelligence_evidence"
    fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    evidence_type: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    asset_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    ingestion_mode: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ResearchEntityMappingRow(Base):
    __tablename__ = "research_entity_mappings"
    __table_args__ = (
        Index("ix_research_entity_mapping_lookup", "chain", "address", "observed_at"),
    )

    fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    chain: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    address: Mapped[str] = mapped_column(String(180), nullable=False, index=True)
    entity_id: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    effective_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ResearchInfluenceEntityRow(Base):
    __tablename__ = "research_influence_entities"

    fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    entity_id: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    related_assets: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ResearchProjectDocumentRow(Base):
    __tablename__ = "research_project_documents"

    fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    asset_id: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    version: Mapped[str] = mapped_column(String(100), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    content_hash: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ResearchSourceAuditRow(Base):
    __tablename__ = "research_source_audits"

    fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    provider: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    access_class: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    activated: Mapped[bool] = mapped_column(Boolean, nullable=False)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ResearchForwardTrialEventRow(Base):
    __tablename__ = "research_forward_trial_events"
    __table_args__ = (
        UniqueConstraint("experiment_id", "sequence", name="uq_research_forward_trial_sequence"),
    )

    event_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    experiment_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    enrollment_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    trade_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    sequence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source: Mapped[str] = mapped_column(String(120), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ResearchForwardNCheckpointRow(Base):
    __tablename__ = "research_forward_n_checkpoints"

    checkpoint_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    experiment_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    authoritative_n: Mapped[int] = mapped_column(Integer, nullable=False)
    ledger_last_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    ledger_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    reason: Mapped[str] = mapped_column(String(120), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ResearchPumpEventRow(Base):
    __tablename__ = "research_pump_events"

    event_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    direction: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ResearchMissedOpportunityRow(Base):
    __tablename__ = "research_missed_opportunities"

    observation_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    pump_event_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    classification: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class ResearchDecisionQualityRow(Base):
    __tablename__ = "research_decision_quality"

    assessment_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    enrollment_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    trade_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    assessed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    process_quality: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    outcome: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    process_input_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
