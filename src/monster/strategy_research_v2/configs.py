from __future__ import annotations

from monster.strategy_research_v2.strategies import (
    BroadMarketParticipationStrategy,
    BroadParticipationConfig,
    CrowdingAvoidanceConfig,
    CrowdingAvoidanceStrategy,
    DeleveragingRecoveryConfig,
    DeleveragingRecoveryStrategy,
    LeverageBuildupConfig,
    LeverageBuildupContinuation,
    MultiTimeframePullbackConfig,
    MultiTimeframePullbackStrategy,
    RelativeStrengthDerivativesConfig,
    RelativeStrengthDerivativesStrategy,
)


def preregistered_v2_strategies():
    """Exactly one frozen, non-optimized primary config per Phase 9.4 family."""
    return (
        LeverageBuildupContinuation(LeverageBuildupConfig()),
        CrowdingAvoidanceStrategy(CrowdingAvoidanceConfig()),
        DeleveragingRecoveryStrategy(DeleveragingRecoveryConfig()),
        BroadMarketParticipationStrategy(BroadParticipationConfig()),
        RelativeStrengthDerivativesStrategy(RelativeStrengthDerivativesConfig()),
        MultiTimeframePullbackStrategy(MultiTimeframePullbackConfig()),
    )
