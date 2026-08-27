from decimal import Decimal

from monster.derivatives.models import BasisState, DerivativesMarketState, FundingState, OIState
from monster.market_context.models import AlignmentState, LeadershipState, RelativeStrengthState, StablecoinState, TrendState, VolatilityState
from monster.strategy_research_v2.models import FilterOutcome, ResearchActionV2
from monster.strategy_research_v2.strategies import (
    BroadMarketParticipationStrategy, BroadParticipationConfig,
    CrowdingAvoidanceConfig, CrowdingAvoidanceStrategy, CrowdingFilter,
    DeleveragingRecoveryConfig, DeleveragingRecoveryStrategy,
    LeverageBuildupConfig, LeverageBuildupContinuation,
    MultiTimeframePullbackConfig, MultiTimeframePullbackStrategy,
    RelativeStrengthDerivativesConfig, RelativeStrengthDerivativesStrategy,
    StablecoinStressFilter,
)
from tests.strategy_research_v2.helpers import derivatives, evidence, market


def test_leverage_buildup_positive_scenario():
    assert LeverageBuildupContinuation(LeverageBuildupConfig()).decide(evidence()).action is ResearchActionV2.OPEN_LONG


def test_leverage_buildup_rejected_by_crowding():
    value = evidence(derivative=derivatives(funding_state=FundingState.STRONGLY_POSITIVE))
    assert LeverageBuildupContinuation(LeverageBuildupConfig()).decide(value).action is ResearchActionV2.WATCH


def test_crowding_filter_blocks():
    value = evidence(derivative=derivatives(oi_state=OIState.RAPIDLY_RISING, oi_change_15m=Decimal("0.03")))
    result = CrowdingFilter(rapid_oi=Decimal("0.02"), narrow_breadth=Decimal("0.4")).evaluate(value)
    assert result.outcome is FilterOutcome.BLOCK


def test_crowding_filter_allows():
    result = CrowdingAvoidanceStrategy(CrowdingAvoidanceConfig()).decide(evidence(baseline=True))
    assert result.action is ResearchActionV2.OPEN_LONG


def test_deleveraging_recovery_valid():
    value = evidence(
        derivative=derivatives(
            prior_market_state=DerivativesMarketState.DELEVERAGING,
            market_state=DerivativesMarketState.NORMAL,
            oi_state=OIState.STABLE,
        ),
        market_context=market(prior_volatility_stress=True, breadth_recovering=True),
    )
    assert DeleveragingRecoveryStrategy(DeleveragingRecoveryConfig()).decide(value).action is ResearchActionV2.OPEN_LONG


def test_deleveraging_recovery_premature():
    result = DeleveragingRecoveryStrategy(DeleveragingRecoveryConfig()).decide(evidence())
    assert result.action is ResearchActionV2.WATCH


def test_broad_participation_valid():
    assert BroadMarketParticipationStrategy(BroadParticipationConfig()).decide(evidence()).action is ResearchActionV2.OPEN_LONG


def test_narrow_market_rejected():
    value = evidence(market_context=market(breadth_positive_1h=Decimal("0.25"), leadership=LeadershipState.NARROW_MARKET))
    assert BroadMarketParticipationStrategy(BroadParticipationConfig()).decide(value).action is ResearchActionV2.WATCH


def test_relative_strength_with_derivatives_confirmation():
    assert RelativeStrengthDerivativesStrategy(RelativeStrengthDerivativesConfig()).decide(evidence()).action is ResearchActionV2.OPEN_LONG


def test_relative_strength_without_confirmation_rejected():
    value = evidence(derivative=derivatives(oi_state=OIState.FALLING, basis_state=BasisState.EXTREME_PREMIUM))
    assert RelativeStrengthDerivativesStrategy(RelativeStrengthDerivativesConfig()).decide(value).action is ResearchActionV2.WATCH


def test_multi_timeframe_pullback_valid():
    value = evidence(market_context=market(return_5m=Decimal("-0.002"), return_15m=Decimal("-0.003"), trend_5m=TrendState.DOWN, trend_15m=TrendState.DOWN))
    assert MultiTimeframePullbackStrategy(MultiTimeframePullbackConfig()).decide(value).action is ResearchActionV2.OPEN_LONG


def test_pullback_against_four_hour_trend_rejected():
    value = evidence(market_context=market(return_5m=Decimal("-0.002"), return_15m=Decimal("-0.003"), trend_4h=TrendState.DOWN))
    assert MultiTimeframePullbackStrategy(MultiTimeframePullbackConfig()).decide(value).action is ResearchActionV2.WATCH


def test_stablecoin_stress_filter_blocks():
    value = evidence(market_context=market(usdt_state=StablecoinState.SEVERE_DEPEG))
    assert StablecoinStressFilter().evaluate(value).outcome is FilterOutcome.BLOCK


def test_stablecoin_filter_allows_healthy_quotes():
    assert StablecoinStressFilter().evaluate(evidence()).outcome is FilterOutcome.ALLOW


def test_extreme_volatility_blocks_pullback():
    value = evidence(market_context=market(return_5m=Decimal("-0.002"), return_15m=Decimal("-0.003"), volatility_15m=VolatilityState.EXTREME))
    assert MultiTimeframePullbackStrategy(MultiTimeframePullbackConfig()).decide(value).action is ResearchActionV2.WATCH
