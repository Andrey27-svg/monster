from __future__ import annotations

from monster.decision.models import (
    DecisionAction,
    DecisionPosition,
    DecisionResult,
    TradeThesis,
)
from monster.risk.models import RiskAction, TradeIntent


def decision_to_thesis(decision: DecisionResult) -> TradeThesis | None:
    if decision.action is not DecisionAction.OPEN_LONG:
        return None
    if (
        decision.thesis_id is None
        or decision.stop_reference is None
        or decision.invalidation is None
        or decision.max_holding_period is None
    ):
        raise ValueError("OPEN_LONG decision is missing its thesis risk definition")
    return TradeThesis(
        thesis_id=decision.thesis_id,
        symbol=decision.symbol,
        created_at=decision.as_of,
        entry_rationale=decision.reason_codes,
        reason_codes=decision.reason_codes,
        invalidation=decision.invalidation,
        stop_reference=decision.stop_reference,
        take_profit_reference=decision.take_profit_reference,
        max_holding_period=decision.max_holding_period,
        decision_version=decision.decision_version,
        originating_decision_id=decision.decision_id,
    )


def decision_to_trade_intent(
    decision: DecisionResult,
    *,
    position: DecisionPosition | None = None,
) -> TradeIntent | None:
    if not decision.action.executable:
        return None
    if decision.thesis_id is None:
        raise ValueError("executable decision requires thesis_id")
    if decision.action is DecisionAction.OPEN_LONG:
        if decision.stop_reference is None:
            raise ValueError("OPEN_LONG decision requires stop_reference")
        action = RiskAction.OPEN_LONG
    else:
        if position is None:
            raise ValueError("exit decision requires an open position")
        action = (
            RiskAction.PARTIAL_CLOSE
            if decision.action is DecisionAction.PARTIAL_CLOSE
            else RiskAction.CLOSE
        )
    horizon = (
        f"{int(decision.max_holding_period.total_seconds())}s"
        if decision.max_holding_period is not None
        else None
    )
    return TradeIntent(
        intent_id=decision.decision_id,
        thesis_id=decision.thesis_id,
        symbol=decision.symbol,
        requested_action=action,
        entry_reference_price=decision.input_snapshot.current_price,
        stop_price=decision.stop_reference,
        target_price=decision.take_profit_reference,
        confidence=decision.confidence,
        horizon=horizon,
        position_id=position.position_id if position is not None else None,
        created_at=decision.as_of,
    )
