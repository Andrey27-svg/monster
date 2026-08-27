from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

from monster.common.fingerprint import fingerprint


class RegimeConfig(BaseModel):
    """Versioned engineering priors; intentionally not fitted to trade outcomes."""

    model_config = ConfigDict(frozen=True)

    regime_version: str = "market-regime-v1"
    shock_version: str = "systemic-shock-v1"
    shadow_mode: bool = True
    enforcement_enabled: bool = False
    correlation_window: int = Field(default=60, ge=20, le=240)
    volatility_window: int = Field(default=15, ge=5, le=60)
    volatility_baseline_window: int = Field(default=120, ge=60, le=1440)
    minimum_symbols: int = Field(default=9, ge=3, le=12)
    strong_momentum: float = Field(default=0.01, gt=0)
    cross_exchange_minor_bps: float = Field(default=5.0, gt=0)
    cross_exchange_significant_bps: float = Field(default=20.0, gt=0)
    high_volatility_score: float = Field(default=0.65, ge=0, le=1)
    trend_threshold: float = Field(default=0.22, gt=0, lt=1)
    sideways_threshold: float = Field(default=0.10, gt=0, lt=1)
    caution_threshold: float = Field(default=0.30, ge=0, le=1)
    defensive_threshold: float = Field(default=0.55, ge=0, le=1)
    halt_threshold: float = Field(default=0.80, ge=0, le=1)
    recovery_margin: float = Field(default=0.08, ge=0, le=0.25)
    confirmation_steps: int = Field(default=2, ge=1, le=10)
    minimum_dwell_steps: int = Field(default=2, ge=1, le=60)
    audit_max_entries: int = Field(default=4096, ge=1, le=100000)

    @model_validator(mode="after")
    def validate_contract(self) -> "RegimeConfig":
        if not self.shadow_mode or self.enforcement_enabled:
            raise ValueError("Phase 7.0 must remain shadow-only")
        if not (
            self.caution_threshold
            < self.defensive_threshold
            < self.halt_threshold
        ):
            raise ValueError("shock thresholds must be strictly increasing")
        if self.sideways_threshold >= self.trend_threshold:
            raise ValueError("sideways threshold must be below trend threshold")
        if self.cross_exchange_minor_bps >= self.cross_exchange_significant_bps:
            raise ValueError("cross-exchange thresholds must be increasing")
        return self

    @property
    def required_candles(self) -> int:
        return max(
            61,
            self.correlation_window + 1,
            self.volatility_baseline_window + self.volatility_window + 1,
        )

    @property
    def config_fingerprint(self) -> str:
        return fingerprint(self.model_dump(mode="json"))
