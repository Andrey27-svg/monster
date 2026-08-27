from __future__ import annotations

from functools import lru_cache
from decimal import Decimal
from typing import Annotated, Any

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from monster.market.models import Symbol


DEFAULT_MARKET_SYMBOLS = tuple(Symbol)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="MONSTER_",
        extra="ignore",
    )

    app_name: str = "Monster Market Observer"
    environment: str = "development"
    log_level: str = "INFO"
    database_url: str = "postgresql+asyncpg://monster:monster@localhost:5432/monster"
    database_required: bool = True
    market_data_enabled: bool = True
    market_data_ws_url: str = "wss://data-stream.binance.vision/stream"
    market_data_rest_url: str = "https://data-api.binance.vision"
    market_data_max_age_seconds: float = Field(default=10.0, gt=0)
    market_data_future_tolerance_seconds: float = Field(default=5.0, ge=0)
    market_data_backfill_limit: int = Field(default=500, ge=1, le=1000)
    market_data_reconnect_initial_seconds: float = Field(default=1.0, gt=0)
    market_data_reconnect_max_seconds: float = Field(default=30.0, gt=0)
    multi_exchange_enabled: bool = True
    multi_exchange_shadow_mode: bool = True
    bybit_market_data_ws_url: str = "wss://stream.bybit.com/v5/public/spot"
    bybit_market_data_rest_url: str = "https://api.bybit.com"
    bybit_reconnect_initial_seconds: float = Field(default=1.0, gt=0)
    bybit_reconnect_max_seconds: float = Field(default=30.0, gt=0)
    bybit_rest_max_retries: int = Field(default=4, ge=0, le=8)
    bybit_rest_retry_initial_seconds: float = Field(default=0.5, ge=0, le=10)
    multi_exchange_orderbook_depth: int = Field(default=50, ge=1, le=100)
    multi_exchange_binance_orderbook_interval_seconds: float = Field(default=30, gt=0)
    multi_exchange_snapshot_interval_seconds: float = Field(default=60, gt=0)
    multi_exchange_max_freshness_seconds: Decimal = Field(default=Decimal("120"), gt=0)
    multi_exchange_minor_divergence_bps: Decimal = Field(default=Decimal("5"), ge=0)
    multi_exchange_significant_divergence_bps: Decimal = Field(default=Decimal("20"), gt=0)
    multi_exchange_price_sanity_ratio: Decimal = Field(default=Decimal("2"), gt=1)
    multi_exchange_audit_max_entries: int = Field(default=4096, ge=12, le=100000)
    regime_enabled: bool = True
    regime_shadow_mode: bool = True
    systemic_shock_shadow_mode: bool = True
    systemic_shock_enforcement_enabled: bool = False
    regime_update_interval_seconds: float = Field(default=60.0, gt=0)
    regime_correlation_window: int = Field(default=60, ge=20, le=240)
    regime_volatility_window: int = Field(default=15, ge=5, le=60)
    regime_volatility_baseline_window: int = Field(default=120, ge=60, le=1440)
    regime_minimum_symbols: int = Field(default=9, ge=3, le=12)
    regime_high_volatility_score: float = Field(default=0.65, ge=0, le=1)
    regime_trend_threshold: float = Field(default=0.22, gt=0, lt=1)
    regime_sideways_threshold: float = Field(default=0.10, gt=0, lt=1)
    systemic_shock_caution_threshold: float = Field(default=0.30, ge=0, le=1)
    systemic_shock_defensive_threshold: float = Field(default=0.55, ge=0, le=1)
    systemic_shock_halt_threshold: float = Field(default=0.80, ge=0, le=1)
    systemic_shock_recovery_margin: float = Field(default=0.08, ge=0, le=0.25)
    systemic_shock_confirmation_steps: int = Field(default=2, ge=1, le=10)
    systemic_shock_minimum_dwell_steps: int = Field(default=2, ge=1, le=60)
    features_history_limit: int = Field(default=500, ge=61, le=5000)
    features_max_age_seconds: float = Field(default=120.0, gt=0)
    market_symbols: Annotated[tuple[Symbol, ...], NoDecode] = Field(
        default=DEFAULT_MARKET_SYMBOLS, min_length=10, max_length=20
    )
    scanner_quiet_max_score: float = Field(default=30.0, ge=0, le=100)
    scanner_normal_max_score: float = Field(default=55.0, ge=0, le=100)
    scanner_interesting_max_score: float = Field(default=75.0, ge=0, le=100)
    paper_starting_balance_rub: Decimal = Field(default=Decimal("1000"), gt=0)
    paper_rub_per_usdt: Decimal = Field(default=Decimal("80"), gt=0)
    paper_fee_bps: Decimal = Field(default=Decimal("10"), ge=0, le=1000)
    paper_spread_bps: Decimal = Field(default=Decimal("5"), ge=0, le=1000)
    paper_slippage_bps: Decimal = Field(default=Decimal("5"), ge=0, le=1000)
    paper_max_price_age_seconds: Decimal = Field(default=Decimal("120"), gt=0)
    paper_order_book_depth_limit: int = Field(default=100, ge=1, le=100)
    paper_order_book_max_age_seconds: Decimal = Field(default=Decimal("2"), gt=0)
    paper_execution_fallback_enabled: bool = False
    # Test-harness compatibility only; the API also requires environment=test.
    paper_manual_open_enabled: bool = False
    paper_adverse_buffer_bps: Decimal = Field(default=Decimal("0"), ge=0, le=1000)
    replay_warmup_candles: int = Field(default=500, ge=61, le=5000)
    replay_historical_spread_bps: Decimal = Field(default=Decimal("5"), ge=0, le=1000)
    replay_historical_slippage_bps: Decimal = Field(default=Decimal("5"), ge=0, le=1000)
    replay_historical_fee_bps: Decimal = Field(default=Decimal("10"), ge=0, le=1000)
    risk_policy_version: str = Field(default="risk-v1", min_length=1, max_length=50)
    risk_max_risk_per_thesis_pct: Decimal = Field(default=Decimal("0.005"), gt=0, le=1)
    risk_max_notional_per_position_pct: Decimal = Field(default=Decimal("0.10"), gt=0, le=1)
    risk_max_symbol_exposure_pct: Decimal = Field(default=Decimal("0.15"), gt=0, le=1)
    risk_max_total_exposure_pct: Decimal = Field(default=Decimal("0.40"), gt=0, le=1)
    risk_max_correlated_cluster_exposure_pct: Decimal = Field(default=Decimal("0.30"), gt=0, le=1)
    risk_max_daily_loss_pct: Decimal = Field(default=Decimal("0.02"), gt=0, le=1)
    risk_reduced_drawdown_pct: Decimal = Field(default=Decimal("0.05"), gt=0, le=1)
    risk_max_drawdown_pct: Decimal = Field(default=Decimal("0.10"), gt=0, le=1)
    risk_reduced_size_multiplier: Decimal = Field(default=Decimal("0.50"), gt=0, lt=1)
    risk_max_open_positions: int = Field(default=5, ge=1, le=100)
    risk_minimum_cash_reserve_pct: Decimal = Field(default=Decimal("0.20"), ge=0, lt=1)
    risk_estimated_execution_cost_bps: Decimal = Field(default=Decimal("30"), ge=0, le=1000)
    risk_account_snapshot_max_age_seconds: Decimal = Field(default=Decimal("5"), gt=0)
    decision_version: str = Field(default="baseline-v1", min_length=1, max_length=50)
    decision_minimum_return_5m: Decimal = Decimal("0.002")
    decision_minimum_return_15m: Decimal = Decimal("0")
    decision_minimum_momentum_15m_pct: Decimal = Decimal("0.004")
    decision_minimum_ema_20_vs_50: Decimal = Decimal("0.001")
    decision_minimum_distance_from_sma_20: Decimal = Decimal("0")
    decision_minimum_distance_from_sma_50: Decimal = Decimal("0")
    decision_minimum_volume_ratio: Decimal = Field(default=Decimal("1.10"), ge=0)
    decision_minimum_volume_zscore: Decimal = Decimal("0.50")
    decision_maximum_realized_volatility_60m: Decimal = Field(
        default=Decimal("0.01"), gt=0
    )
    decision_maximum_atr_pct: Decimal = Field(default=Decimal("0.04"), gt=0)
    decision_minimum_rsi: Decimal = Field(default=Decimal("52"), ge=0, le=100)
    decision_maximum_rsi: Decimal = Field(default=Decimal("72"), ge=0, le=100)
    decision_minimum_bollinger_position: Decimal = Decimal("0.45")
    decision_maximum_bollinger_position: Decimal = Decimal("0.95")
    decision_maximum_distance_from_sma_20: Decimal = Field(
        default=Decimal("0.06"), gt=0
    )
    decision_minimum_confirmations: int = Field(default=5, ge=2, le=6)
    decision_stop_atr_multiple: Decimal = Field(default=Decimal("2"), gt=0)
    decision_support_buffer_atr: Decimal = Field(default=Decimal("0.25"), ge=0)
    decision_take_profit_reward_risk: Decimal = Field(default=Decimal("2"), gt=0)
    decision_partial_close_reward_risk: Decimal = Field(default=Decimal("1"), gt=0)
    decision_partial_close_fraction: Decimal = Field(default=Decimal("0.5"), gt=0, lt=1)
    decision_max_holding_minutes: int = Field(default=60, ge=1, le=10080)
    decision_opposite_momentum_15m_pct: Decimal = Decimal("-0.008")
    decision_maximum_price_snapshot_deviation_pct: Decimal = Field(
        default=Decimal("0.001"), ge=0
    )
    decision_requested_open_notional_rub: Decimal = Field(default=Decimal("100"), gt=0)
    experiment_max_workers: int = Field(default=1, ge=1, le=2)
    experiment_batch_size: int = Field(default=10, ge=1, le=100)
    experiment_max_rss_mb: int = Field(default=2048, ge=128)
    experiment_rss_soft_limit_mb: int = Field(default=1536, ge=128)
    experiment_max_average_cpu_percent: float = Field(default=75.0, gt=0, le=100)
    experiment_cpu_soft_limit_percent: float = Field(default=60.0, gt=0, le=100)
    experiment_disk_output_limit_mb: int = Field(default=2048, ge=16)
    experiment_cold_archive_limit_mb: int = Field(default=512, ge=16)
    experiment_minimum_free_disk_reserve_mb: int = Field(default=10240, ge=512)
    experiment_audit_write_buffer_rows: int = Field(default=100, ge=1, le=1000)
    experiment_cache_max_entries: int = Field(default=4096, ge=1, le=100000)
    experiment_checkpoint_interval_steps: int = Field(default=300, ge=1, le=100000)
    experiment_progress_interval_steps: int = Field(default=60, ge=1, le=100000)
    experiment_adaptive_pause_seconds: float = Field(default=0.05, ge=0, le=5)
    experiment_code_build_fingerprint: str = Field(
        default="monster-phase6.7a", min_length=1, max_length=100
    )
    runtime_recovery_enabled: bool = True
    runtime_backfill_max_workers: int = Field(default=1, ge=1, le=2)
    runtime_backfill_max_retries: int = Field(default=4, ge=0, le=8)
    runtime_backfill_retry_initial_seconds: float = Field(default=0.5, ge=0, le=10)
    runtime_initial_lookback_candles: int = Field(default=500, ge=61, le=1000)
    runtime_minimum_free_disk_mb: int = Field(default=2048, ge=512)
    runtime_minimum_free_memory_mb: int = Field(default=512, ge=128)
    runtime_backup_retention: int = Field(default=3, ge=1, le=10)
    runtime_gpu_enabled: bool = False
    intelligence_enabled: bool = True
    intelligence_polling_enabled: bool = True
    intelligence_max_workers: int = Field(default=1, ge=1, le=2)
    intelligence_max_response_bytes: int = Field(default=2_000_000, ge=1024, le=10_000_000)
    intelligence_max_raw_chars: int = Field(default=200_000, ge=1000, le=1_000_000)
    intelligence_max_normalized_chars: int = Field(default=100_000, ge=1000, le=500_000)
    intelligence_feed_max_items: int = Field(default=100, ge=1, le=500)
    intelligence_dedup_candidate_limit: int = Field(default=1000, ge=10, le=10000)
    intelligence_near_duplicate_threshold: float = Field(default=0.82, ge=0.5, le=1)
    intelligence_request_timeout_seconds: float = Field(default=15.0, gt=0, le=60)
    intelligence_max_retries: int = Field(default=2, ge=0, le=5)
    intelligence_retry_initial_seconds: float = Field(default=0.5, ge=0, le=10)
    intelligence_gpu_enabled: bool = False
    autopsy_enabled: bool = True
    autopsy_max_workers: int = Field(default=1, ge=1, le=2)
    autopsy_max_trades_per_run: int = Field(default=200, ge=1, le=1000)
    autopsy_gpu_enabled: bool = False
    forward_validation_enabled: bool = True
    forward_poll_interval_seconds: float = Field(default=5.0, gt=0, le=300)
    forward_max_workers: int = Field(default=1, ge=1, le=2)
    forward_scan_limit: int = Field(default=1000, ge=1, le=10000)
    forward_account_id: str = Field(default="default", min_length=1, max_length=100)
    forward_gpu_enabled: bool = False
    agent_sandbox_enabled: bool = True
    agent_provider: str = Field(default="disabled", pattern=r"^(disabled|deterministic)$")
    agent_max_workers: int = Field(default=1, ge=1, le=2)
    agent_max_calls_per_run: int = Field(default=6, ge=1, le=12)
    agent_max_tokens_per_run: int = Field(default=24000, ge=256, le=250000)
    agent_max_output_tokens: int = Field(default=1500, ge=128, le=16384)
    agent_max_retries: int = Field(default=0, ge=0, le=2)
    agent_request_timeout_seconds: float = Field(default=30, ge=0.1, le=120)
    agent_max_wall_clock_seconds: float = Field(default=180, ge=1, le=600)
    agent_max_bundle_bytes: int = Field(default=65536, ge=1024, le=1000000)
    agent_max_bundle_items: int = Field(default=150, ge=1, le=500)
    agent_gpu_enabled: bool = False
    research_evidence_enabled: bool = True
    research_evidence_queue_size: int = Field(default=64, ge=12, le=512)
    research_derivatives_interval_seconds: float = Field(default=300, ge=60, le=3600)
    research_stablecoin_interval_seconds: float = Field(default=60, ge=30, le=600)
    research_liveness_stale_seconds: float = Field(default=180, ge=60, le=900)
    research_historical_warmup_days: int = Field(default=21, ge=1, le=31)
    research_gpu_enabled: bool = False

    @field_validator("market_symbols", mode="before")
    @classmethod
    def parse_market_symbols(cls, value: Any) -> Any:
        if isinstance(value, str):
            return tuple(part.strip().upper() for part in value.split(",") if part.strip())
        return value

    @model_validator(mode="after")
    def validate_scanner_configuration(self) -> Settings:
        if len(set(self.market_symbols)) != len(self.market_symbols):
            raise ValueError("market_symbols must be unique")
        if not (
            self.scanner_quiet_max_score
            < self.scanner_normal_max_score
            < self.scanner_interesting_max_score
        ):
            raise ValueError("scanner score thresholds must be strictly increasing")
        if self.risk_reduced_drawdown_pct >= self.risk_max_drawdown_pct:
            raise ValueError("reduced drawdown threshold must be below max drawdown")
        if self.decision_minimum_rsi >= self.decision_maximum_rsi:
            raise ValueError("decision minimum RSI must be below maximum RSI")
        if not self.multi_exchange_shadow_mode:
            raise ValueError("Phase 6.75 multi-exchange layer must remain shadow-only")
        if (
            not self.regime_shadow_mode
            or not self.systemic_shock_shadow_mode
            or self.systemic_shock_enforcement_enabled
        ):
            raise ValueError("Phase 7.0 regime/shock layer must remain shadow-only")
        if not (
            self.systemic_shock_caution_threshold
            < self.systemic_shock_defensive_threshold
            < self.systemic_shock_halt_threshold
        ):
            raise ValueError("systemic shock thresholds must be increasing")
        if self.regime_sideways_threshold >= self.regime_trend_threshold:
            raise ValueError("regime sideways threshold must be below trend threshold")
        if (
            self.multi_exchange_minor_divergence_bps
            >= self.multi_exchange_significant_divergence_bps
        ):
            raise ValueError("cross-exchange divergence thresholds must be increasing")
        if (
            self.decision_minimum_bollinger_position
            >= self.decision_maximum_bollinger_position
        ):
            raise ValueError("decision Bollinger range must be increasing")
        if (
            self.decision_partial_close_reward_risk
            >= self.decision_take_profit_reward_risk
        ):
            raise ValueError("decision partial target must be below take profit target")
        if self.runtime_gpu_enabled:
            raise ValueError("Phase 7.6 runtime recovery must remain CPU-only")
        if self.intelligence_gpu_enabled:
            raise ValueError("Phase 8.0 source intelligence must remain CPU-only")
        if self.autopsy_gpu_enabled:
            raise ValueError("Phase 8.5 trade autopsy must remain CPU-only")
        if self.forward_gpu_enabled:
            raise ValueError("Phase 8.6 forward validation must remain CPU-only")
        if self.agent_gpu_enabled:
            raise ValueError("Phase 9.0A agent sandbox must remain CPU-only")
        if self.research_gpu_enabled:
            raise ValueError("Phase 9.4.1 research evidence must remain CPU-only")
        if self.intelligence_max_normalized_chars > self.intelligence_max_raw_chars:
            raise ValueError("normalized intelligence content limit cannot exceed raw limit")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
