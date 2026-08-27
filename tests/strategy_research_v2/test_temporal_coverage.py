from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from monster.market.models import Symbol
from monster.market_context.models import TrendState
from monster.strategy_research_v2.audit import audit_available_evidence
from monster.strategy_research_v2.configs import preregistered_v2_strategies
from monster.strategy_research_v2.models import ResearchActionV2, StrategyEvidence
from monster.strategy_research_v2.runner import build_real_artifact_evidence
from monster.strategy_research_v2.strategies import (
    LeverageBuildupConfig,
    LeverageBuildupContinuation,
    MultiTimeframePullbackConfig,
    MultiTimeframePullbackStrategy,
)
from tests.strategy_research_v2.helpers import NOW, derivatives, evidence, market


def test_future_oi_blocked():
    with pytest.raises(ValueError, match="future derivatives"):
        evidence(derivative=derivatives(oi_observed_at=NOW + timedelta(seconds=1)))


def test_future_funding_blocked():
    with pytest.raises(ValueError, match="future derivatives"):
        evidence(derivative=derivatives(funding_observed_at=NOW + timedelta(seconds=1)))


def test_future_basis_blocked():
    with pytest.raises(ValueError, match="future derivatives"):
        evidence(derivative=derivatives(basis_observed_at=NOW + timedelta(seconds=1)))


def test_future_breadth_blocked():
    with pytest.raises(ValueError, match="future market component"):
        evidence(market_context=market(breadth_observed_at=NOW + timedelta(seconds=1)))


def test_future_relative_strength_blocked():
    with pytest.raises(ValueError, match="future market component"):
        evidence(market_context=market(relative_strength_observed_at=NOW + timedelta(seconds=1)))


def test_future_stablecoin_blocked():
    with pytest.raises(ValueError, match="future market component"):
        evidence(market_context=market(stablecoin_observed_at=NOW + timedelta(seconds=1)))


def test_forming_or_incomplete_four_hour_candle_blocked():
    value = evidence(market_context=market(four_hour_complete=False))
    result = LeverageBuildupContinuation(LeverageBuildupConfig()).decide(value)
    assert result.action is ResearchActionV2.NO_ACTION
    assert result.reason_codes == ("FOUR_HOUR_CONTEXT_INCOMPLETE",)


def test_missing_context_fails_closed():
    value = StrategyEvidence(symbol=Symbol.SOL_USDT, as_of=NOW, derivatives=None, market=None)
    result = LeverageBuildupContinuation(LeverageBuildupConfig()).decide(value)
    assert result.action is ResearchActionV2.NO_ACTION


def test_stale_derivatives_fail_closed():
    old = NOW - timedelta(minutes=11)
    value = evidence(
        as_of=NOW,
        derivative=derivatives(
            as_of=old,
            funding_observed_at=old,
            oi_observed_at=old,
            basis_observed_at=old,
        ),
    )
    result = LeverageBuildupContinuation(LeverageBuildupConfig()).decide(value)
    assert result.action is ResearchActionV2.NO_ACTION
    assert result.reason_codes == ("DERIVATIVES_CONTEXT_STALE",)


def test_one_day_context_required_for_pullback():
    value = evidence(market_context=market(one_day_complete=False, trend_1d=TrendState.UNKNOWN))
    result = MultiTimeframePullbackStrategy(MultiTimeframePullbackConfig()).decide(value)
    assert result.action is ResearchActionV2.NO_ACTION
    assert result.reason_codes == ("ONE_DAY_CONTEXT_INCOMPLETE",)


def test_strategy_decision_is_deterministic():
    strategy = LeverageBuildupContinuation(LeverageBuildupConfig())
    assert strategy.decide(evidence()) == strategy.decide(evidence())


def test_config_fingerprint_stable():
    left = LeverageBuildupContinuation(LeverageBuildupConfig()).spec.config_fingerprint
    right = LeverageBuildupContinuation(LeverageBuildupConfig()).spec.config_fingerprint
    assert left == right and len(left) == 64


def test_real_overlap_audit_is_fail_closed():
    value = audit_available_evidence()
    assert value.joint_evaluable_minutes == 0
    assert value.financial_primary_run_allowed is False
    assert "DERIVATIVES_AND_MARKET_CONTEXT_SNAPSHOTS_NOT_CONTEMPORANEOUS" in value.reason_codes
    spot = next(item for item in value.sources if item.data_type == "SPOT_CANDLES_PHASE9_1_1")
    assert spot.observation_count == 524400
    assert spot.symbols == 12


def test_real_artifact_evidence_has_all_twelve_symbols():
    values = build_real_artifact_evidence()
    assert len(values) == 12
    assert len({item.symbol for item in values}) == 12


def test_real_artifact_decisions_all_fail_closed():
    values = build_real_artifact_evidence()
    for strategy in preregistered_v2_strategies():
        assert all(strategy.decide(item).action is ResearchActionV2.NO_ACTION for item in values)


def test_no_neutral_imputation_when_basis_missing():
    value = evidence(derivative=derivatives(basis_observed_at=None, basis_pct=None))
    result = LeverageBuildupContinuation(LeverageBuildupConfig()).decide(value)
    assert result.action is ResearchActionV2.NO_ACTION
    assert "DERIVATIVES_COMPONENT_MISSING" in result.reason_codes


def test_market_timestamp_after_as_of_is_rejected():
    with pytest.raises(ValueError, match="future market context"):
        StrategyEvidence(
            symbol=Symbol.SOL_USDT,
            as_of=NOW,
            derivatives=derivatives(),
            market=market(as_of=NOW + timedelta(minutes=1)),
        )
