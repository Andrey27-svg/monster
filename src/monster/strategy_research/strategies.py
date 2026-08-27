from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel, ConfigDict

from monster.common.fingerprint import fingerprint
from monster.strategy_research.models import (
    ResearchAction, ResearchDecision, ResearchMarketState,
    ResearchStrategySpec, StrategyFamily,
)


class ResearchStrategy(Protocol):
    @property
    def spec(self) -> ResearchStrategySpec: ...
    def decide(self, state: ResearchMarketState) -> ResearchDecision: ...


class StrategyConfig(BaseModel):
    model_config = ConfigDict(frozen=True)


class BaseResearchStrategy:
    strategy_id: str
    strategy_version = "research-v1"
    family: StrategyFamily
    required_features: tuple[str, ...]

    def __init__(self, config: StrategyConfig) -> None:
        self.config = config
        config_payload = config.model_dump(mode="json")
        self._spec = ResearchStrategySpec(
            strategy_id=self.strategy_id,
            strategy_version=self.strategy_version,
            family=self.family,
            config=config_payload,
            config_fingerprint=fingerprint(config_payload),
            required_features=self.required_features,
        )

    @property
    def spec(self) -> ResearchStrategySpec:
        return self._spec

    def decision(self, state: ResearchMarketState, action: ResearchAction,
                 *reasons: str, strength: float | None = None) -> ResearchDecision:
        from decimal import Decimal
        return ResearchDecision(
            strategy_id=self.strategy_id, strategy_version=self.strategy_version,
            config_fingerprint=self.spec.config_fingerprint, symbol=state.symbol,
            as_of=state.as_of, action=action, reason_codes=tuple(reasons),
            signal_strength=(Decimal(str(max(0.0, strength))) if strength is not None else None),
        )

    def unavailable(self, state: ResearchMarketState) -> ResearchDecision | None:
        if not state.ready:
            return self.decision(state, ResearchAction.NO_ACTION, "DATA_NOT_READY")
        if state.market_type not in self.spec.supported_market_types:
            return self.decision(state, ResearchAction.NO_ACTION, "MARKET_TYPE_UNSUPPORTED")
        if state.timeframe not in self.spec.supported_timeframes:
            return self.decision(state, ResearchAction.NO_ACTION, "TIMEFRAME_UNSUPPORTED")
        return None


class TrendConfig(StrategyConfig):
    minimum_return_15m: float = 0.002
    minimum_return_60m: float = 0.004
    minimum_ema_spread: float = 0.0005
    minimum_volume_ratio: float = 1.05
    maximum_realized_60m: float = 0.025


class TrendFollowingStrategy(BaseResearchStrategy):
    strategy_id = "trend-following-v1"
    family = StrategyFamily.TREND_FOLLOWING
    required_features = ("return_15m", "return_60m", "ema_20_vs_ema_50", "volume_ratio", "realized_60m")

    def decide(self, state):
        if invalid := self.unavailable(state): return invalid
        f = state.feature_snapshot.features; assert f is not None
        c = self.config
        flags = (
            f.returns.return_15m >= c.minimum_return_15m,
            f.returns.return_60m >= c.minimum_return_60m,
            f.market_structure.ema_20_vs_ema_50 >= c.minimum_ema_spread,
            f.market_structure.distance_from_sma_20 > 0,
            f.market_structure.distance_from_sma_50 > 0,
            f.volume.volume_ratio >= c.minimum_volume_ratio,
            f.volatility.realized_60m <= c.maximum_realized_60m,
        )
        return self.decision(state, ResearchAction.OPEN_LONG, "CONFIRMED_PERSISTENT_TREND", strength=sum(flags)/len(flags)) if all(flags) else self.decision(state, ResearchAction.WATCH, "TREND_NOT_CONFIRMED", strength=sum(flags)/len(flags))


class BreakoutConfig(StrategyConfig):
    breakout_buffer_pct: float = 0.0002
    maximum_prior_range_pct: float = 0.012
    minimum_volume_ratio: float = 1.20
    minimum_volatility_expansion: float = 1.10


class BreakoutStrategy(BaseResearchStrategy):
    strategy_id = "range-breakout-v1"
    family = StrategyFamily.BREAKOUT
    required_features = ("prior_20_high", "prior_20_range_pct", "volume_ratio", "realized_15m")

    def decide(self, state):
        if invalid := self.unavailable(state): return invalid
        if state.prior_20_high is None or state.prior_20_range_pct is None or state.previous_realized_15m is None:
            return self.decision(state, ResearchAction.NO_ACTION, "PRIOR_STATE_UNAVAILABLE")
        f = state.feature_snapshot.features; assert f is not None
        c = self.config; close = f.market_structure.current_close
        expansion = f.volatility.realized_15m / max(state.previous_realized_15m, 1e-12)
        flags = (
            close >= state.prior_20_high * (1 + c.breakout_buffer_pct),
            state.prior_20_range_pct <= c.maximum_prior_range_pct,
            f.volume.volume_ratio >= c.minimum_volume_ratio,
            expansion >= c.minimum_volatility_expansion,
            f.returns.return_5m > 0,
        )
        return self.decision(state, ResearchAction.OPEN_LONG, "RANGE_BREAKOUT_CONFIRMED", strength=sum(flags)/len(flags)) if all(flags) else self.decision(state, ResearchAction.WATCH, "FALSE_OR_UNCONFIRMED_BREAKOUT", strength=sum(flags)/len(flags))


class MeanReversionConfig(StrategyConfig):
    maximum_bollinger_position: float = 0.05
    maximum_rsi: float = 30.0
    maximum_distance_sma20: float = -0.008
    maximum_return_5m: float = -0.002
    maximum_realized_60m: float = 0.030


class MeanReversionStrategy(BaseResearchStrategy):
    strategy_id = "mean-reversion-long-v1"
    family = StrategyFamily.MEAN_REVERSION
    required_features = ("bollinger_position", "rsi_14", "distance_from_sma_20", "return_5m")

    def decide(self, state):
        if invalid := self.unavailable(state): return invalid
        f = state.feature_snapshot.features; assert f is not None
        c = self.config
        flags = (
            f.bollinger.position <= c.maximum_bollinger_position,
            f.rsi_14 <= c.maximum_rsi,
            f.market_structure.distance_from_sma_20 <= c.maximum_distance_sma20,
            f.returns.return_5m <= c.maximum_return_5m,
            f.volatility.realized_60m <= c.maximum_realized_60m,
        )
        return self.decision(state, ResearchAction.OPEN_LONG, "LONG_OVERSHOOT_REVERSION", strength=sum(flags)/len(flags)) if all(flags) else self.decision(state, ResearchAction.WATCH, "OVERSHOOT_NOT_CONFIRMED", strength=sum(flags)/len(flags))


class VolatilityExpansionConfig(StrategyConfig):
    minimum_volatility_multiple: float = 1.50
    minimum_atr_pct: float = 0.0015
    minimum_volume_ratio: float = 1.30
    minimum_return_5m: float = 0.002


class VolatilityExpansionStrategy(BaseResearchStrategy):
    strategy_id = "volatility-expansion-long-v1"
    family = StrategyFamily.VOLATILITY_EXPANSION
    required_features = ("realized_15m", "previous_realized_15m", "atr_14", "volume_ratio", "return_5m")

    def decide(self, state):
        if invalid := self.unavailable(state): return invalid
        if state.previous_realized_15m is None:
            return self.decision(state, ResearchAction.NO_ACTION, "PRIOR_VOLATILITY_UNAVAILABLE")
        f = state.feature_snapshot.features; assert f is not None
        c = self.config; close = f.market_structure.current_close
        multiple = f.volatility.realized_15m / max(state.previous_realized_15m, 1e-12)
        flags = (
            multiple >= c.minimum_volatility_multiple,
            f.volatility.atr_14 / close >= c.minimum_atr_pct,
            f.volume.volume_ratio >= c.minimum_volume_ratio,
            f.returns.return_5m >= c.minimum_return_5m,
            f.momentum.momentum_15m > 0,
        )
        return self.decision(state, ResearchAction.OPEN_LONG, "DIRECTIONAL_VOLATILITY_EXPANSION", strength=sum(flags)/len(flags)) if all(flags) else self.decision(state, ResearchAction.WATCH, "EXPANSION_NOT_DIRECTIONALLY_CONFIRMED", strength=sum(flags)/len(flags))


class RelativeStrengthConfig(StrategyConfig):
    minimum_excess_return_15m: float = 0.0025
    minimum_excess_return_60m: float = 0.004
    minimum_volume_ratio: float = 1.0


class RelativeStrengthStrategy(BaseResearchStrategy):
    strategy_id = "relative-strength-v1"
    family = StrategyFamily.RELATIVE_STRENGTH
    required_features = ("return_15m", "return_60m", "benchmark_returns", "ema_20_vs_ema_50")

    def decide(self, state):
        if invalid := self.unavailable(state): return invalid
        if state.benchmark is None:
            return self.decision(state, ResearchAction.NO_ACTION, "BENCHMARK_UNAVAILABLE")
        f = state.feature_snapshot.features; assert f is not None
        c = self.config
        excess15 = f.returns.return_15m - state.benchmark.return_15m
        excess60 = f.returns.return_60m - state.benchmark.return_60m
        flags = (
            excess15 >= c.minimum_excess_return_15m,
            excess60 >= c.minimum_excess_return_60m,
            f.returns.return_15m > 0,
            f.market_structure.ema_20_vs_ema_50 > 0,
            f.volume.volume_ratio >= c.minimum_volume_ratio,
        )
        return self.decision(state, ResearchAction.OPEN_LONG, "BENCHMARK_OUTPERFORMANCE", strength=sum(flags)/len(flags)) if all(flags) else self.decision(state, ResearchAction.WATCH, "RELATIVE_STRENGTH_NOT_CONFIRMED", strength=sum(flags)/len(flags))


class MultiHorizonMomentumConfig(StrategyConfig):
    minimum_return_5m: float = 0.001
    minimum_return_15m: float = 0.002
    minimum_return_60m: float = 0.004
    minimum_volume_ratio: float = 1.0


class MultiHorizonMomentumStrategy(BaseResearchStrategy):
    strategy_id = "multi-horizon-momentum-v1"
    family = StrategyFamily.MULTI_HORIZON_MOMENTUM
    required_features = ("return_5m", "return_15m", "return_60m", "momentum_5m", "momentum_15m", "momentum_60m")

    def decide(self, state):
        if invalid := self.unavailable(state): return invalid
        f = state.feature_snapshot.features; assert f is not None
        c = self.config
        flags = (
            f.returns.return_5m >= c.minimum_return_5m,
            f.returns.return_15m >= c.minimum_return_15m,
            f.returns.return_60m >= c.minimum_return_60m,
            f.momentum.momentum_5m > 0,
            f.momentum.momentum_15m > 0,
            f.momentum.momentum_60m > 0,
            f.market_structure.ema_20_vs_ema_50 > 0,
            f.volume.volume_ratio >= c.minimum_volume_ratio,
        )
        return self.decision(state, ResearchAction.OPEN_LONG, "ALIGNED_MULTI_HORIZON_MOMENTUM", strength=sum(flags)/len(flags)) if all(flags) else self.decision(state, ResearchAction.WATCH, "MOMENTUM_HORIZONS_NOT_ALIGNED", strength=sum(flags)/len(flags))
