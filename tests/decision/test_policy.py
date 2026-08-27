from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from monster.decision.models import DecisionAction
from monster.decision.policy import BaselineDecisionPolicy
from monster.decision.reasons import DecisionReason
from monster.scanner.models import ScanState
from tests.decision.helpers import (
    make_context,
    make_position,
    make_thesis,
)


def test_identical_input_produces_identical_decision() -> None:
    policy = BaselineDecisionPolicy()
    context = make_context()

    assert policy.decide(context) == policy.decide(context)


def test_valid_multi_confirmation_setup_opens_with_market_based_stop() -> None:
    result = BaselineDecisionPolicy().decide(make_context())

    assert result.action is DecisionAction.OPEN_LONG
    assert result.stop_reference is not None
    assert result.stop_reference < result.input_snapshot.current_price
    assert result.stop_reference == Decimal("96")
    assert result.take_profit_reference == Decimal("108")
    assert result.thesis_id is not None
    assert DecisionReason.OPEN_BASELINE_LONG.value in result.reason_codes


def test_high_attention_negative_momentum_is_not_automatic_long() -> None:
    context = make_context(scan_state=ScanState.HIGH_ATTENTION)
    assert context.feature_snapshot.features is not None
    features = context.feature_snapshot.features
    negative = context.model_copy(
        update={
            "feature_snapshot": context.feature_snapshot.model_copy(
                update={
                    "features": features.model_copy(
                        update={
                            "returns": features.returns.model_copy(
                                update={"return_5m": -0.03, "return_15m": -0.05}
                            ),
                            "momentum": features.momentum.model_copy(
                                update={"momentum_15m": -5.0}
                            ),
                        }
                    )
                }
            )
        }
    )

    result = BaselineDecisionPolicy().decide(negative)

    assert result.action is DecisionAction.WATCH
    assert DecisionReason.NEGATIVE_DIRECTION.value in result.reason_codes


def test_insufficient_or_stale_data_never_opens() -> None:
    result = BaselineDecisionPolicy().decide(make_context(fresh=False))

    assert result.action is DecisionAction.NO_ACTION
    assert DecisionReason.FEATURE_DATA_STALE.value in result.reason_codes


def test_invalid_market_stop_prevents_open() -> None:
    context = make_context()
    assert context.feature_snapshot.features is not None
    features = context.feature_snapshot.features
    invalid = context.model_copy(
        update={
            "feature_snapshot": context.feature_snapshot.model_copy(
                update={
                    "features": features.model_copy(
                        update={
                            "volatility": features.volatility.model_copy(
                                update={"atr_14": 0.0}
                            )
                        }
                    )
                }
            )
        }
    )

    result = BaselineDecisionPolicy().decide(invalid)

    assert result.action is DecisionAction.WATCH
    assert DecisionReason.INVALID_MARKET_STOP.value in result.reason_codes


def test_existing_position_reuses_thesis_and_holds() -> None:
    result = BaselineDecisionPolicy().decide(
        make_context(position=make_position(), thesis=make_thesis())
    )

    assert result.action is DecisionAction.HOLD
    assert result.thesis_id == "thesis-existing"


def test_stop_and_thesis_invalidation_close_position() -> None:
    result = BaselineDecisionPolicy().decide(
        make_context(
            price="95",
            position=make_position(price="95"),
            thesis=make_thesis(),
        )
    )

    assert result.action is DecisionAction.CLOSE
    assert result.reason_codes == (DecisionReason.STOP_HIT.value,)


def test_max_holding_period_closes_position() -> None:
    result = BaselineDecisionPolicy().decide(
        make_context(
            position=make_position(age=timedelta(minutes=60)),
            thesis=make_thesis(),
        )
    )

    assert result.action is DecisionAction.CLOSE
    assert result.reason_codes == (DecisionReason.MAX_HOLDING_PERIOD.value,)


def test_strong_opposite_structure_closes_position() -> None:
    context = make_context(position=make_position(), thesis=make_thesis())
    assert context.feature_snapshot.features is not None
    features = context.feature_snapshot.features
    opposite = context.model_copy(
        update={
            "feature_snapshot": context.feature_snapshot.model_copy(
                update={
                    "features": features.model_copy(
                        update={
                            "returns": features.returns.model_copy(
                                update={"return_15m": -0.02}
                            ),
                            "momentum": features.momentum.model_copy(
                                update={"momentum_15m": -1.0}
                            ),
                            "market_structure": features.market_structure.model_copy(
                                update={
                                    "ema_20_vs_ema_50": -0.02,
                                    "distance_from_sma_50": -0.02,
                                }
                            ),
                        }
                    )
                }
            )
        }
    )

    result = BaselineDecisionPolicy().decide(opposite)

    assert result.action is DecisionAction.CLOSE
    assert result.reason_codes == (
        DecisionReason.OPPOSITE_MARKET_STRUCTURE.value,
    )


def test_partial_close_then_hold_path() -> None:
    partial = BaselineDecisionPolicy().decide(
        make_context(
            price="105",
            position=make_position(price="105"),
            thesis=make_thesis(),
        )
    )
    held = BaselineDecisionPolicy().decide(
        make_context(
            price="105",
            position=make_position(price="105", partial=True),
            thesis=make_thesis(),
        )
    )

    assert partial.action is DecisionAction.PARTIAL_CLOSE
    assert held.action is DecisionAction.HOLD


def test_take_profit_and_evaluation_end_close() -> None:
    target = BaselineDecisionPolicy().decide(
        make_context(
            price="108",
            position=make_position(price="108", partial=True),
            thesis=make_thesis(),
        )
    )
    final = BaselineDecisionPolicy().decide(
        make_context(
            position=make_position(),
            thesis=make_thesis(),
            evaluation_end=True,
        )
    )

    assert target.action is DecisionAction.CLOSE
    assert target.reason_codes == (DecisionReason.TAKE_PROFIT_HIT.value,)
    assert final.action is DecisionAction.CLOSE
    assert final.reason_codes == (DecisionReason.EVALUATION_PERIOD_END.value,)
