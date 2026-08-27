from __future__ import annotations

from monster.strategy_research.strategies import (
    BreakoutConfig, BreakoutStrategy, MeanReversionConfig, MeanReversionStrategy,
    MultiHorizonMomentumConfig, MultiHorizonMomentumStrategy,
    RelativeStrengthConfig, RelativeStrengthStrategy, TrendConfig,
    TrendFollowingStrategy, VolatilityExpansionConfig,
    VolatilityExpansionStrategy,
)


def preregistered_strategies():
    """One immutable v1 config per family; never selected from replay results."""
    return (
        TrendFollowingStrategy(TrendConfig()),
        BreakoutStrategy(BreakoutConfig()),
        MeanReversionStrategy(MeanReversionConfig()),
        VolatilityExpansionStrategy(VolatilityExpansionConfig()),
        RelativeStrengthStrategy(RelativeStrengthConfig()),
        MultiHorizonMomentumStrategy(MultiHorizonMomentumConfig()),
    )
