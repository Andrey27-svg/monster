from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from monster.common.fingerprint import fingerprint


CAUSAL_PROTOCOL_VERSION = "causal-protocol-v1"
HYPOTHESIS_TAXONOMY_VERSION = "causal-hypothesis-taxonomy-v1"
EXPERIENCE_TAXONOMY_VERSION = "experience-taxonomy-v1"
AUTOPSY_RESULT_VERSION = "trade-autopsy-v1"


class CausalProtocolConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: str = CAUSAL_PROTOCOL_VERSION
    pre_entry_minutes: int = Field(default=60, ge=20, le=1440)
    post_exit_minutes: int = Field(default=30, ge=5, le=1440)
    coincidence_seconds: int = Field(default=60, ge=0, le=3600)
    significant_return_floor: float = Field(default=0.005, gt=0, le=0.1)
    atr_move_multiplier: float = Field(default=1.5, gt=0, le=10)
    systemic_breadth_threshold: float = Field(default=0.60, ge=0.5, le=1)
    abnormal_return_threshold: float = Field(default=0.005, gt=0, le=0.1)
    exchange_divergence_bps: float = Field(default=20.0, gt=0, le=1000)
    late_entry_window_minutes: int = Field(default=15, ge=5, le=120)
    late_entry_fraction: float = Field(default=0.60, ge=0.5, le=1)
    false_breakout_lookback: int = Field(default=20, ge=5, le=200)
    false_breakout_confirmation_candles: int = Field(default=5, ge=1, le=30)
    benchmark_btc_weight: float = Field(default=0.30, ge=0, le=1)
    benchmark_eth_weight: float = Field(default=0.20, ge=0, le=1)
    benchmark_universe_weight: float = Field(default=0.50, ge=0, le=1)
    max_workers: int = Field(default=1, ge=1, le=2)
    max_trades_per_run: int = Field(default=200, ge=1, le=1000)

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.model_dump(mode="python"))

