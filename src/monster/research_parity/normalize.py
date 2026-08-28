from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from monster.common.fingerprint import canonical_value, fingerprint
from monster.decision.models import DecisionExecutionResult, DecisionResult
from monster.paper.models import PaperFill, PositionState


def decimal(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def normalized_position(position: PositionState | None) -> dict[str, Any] | None:
    if position is None:
        return None
    return {
        "symbol": position.symbol.value,
        "opened_at": position.opened_at,
        "entry_price": decimal(position.average_entry_price),
        "quantity": decimal(position.quantity),
        "initial_notional": decimal(position.initial_notional),
        "current_notional": decimal(position.current_notional),
        "realized_pnl": decimal(position.realized_pnl),
        "fees_paid": decimal(position.fees_paid),
        "status": position.status.value,
        "closed_at": position.closed_at,
    }


def normalized_decision(decision: DecisionResult, *, partial_fraction: Decimal) -> dict[str, Any]:
    return {
        "as_of": decision.as_of,
        "symbol": decision.symbol.value,
        "action": decision.action.value,
        "reasons": tuple(sorted(decision.reason_codes)),
        "quantity_fraction": (
            decimal(partial_fraction) if decision.action.value == "PARTIAL_CLOSE"
            else ("1" if decision.action.value == "CLOSE" else None)
        ),
        "stop": decimal(decision.stop_reference),
        "target": decimal(decision.take_profit_reference),
        "invalidation": decision.invalidation,
        "max_holding_seconds": (
            int(decision.max_holding_period.total_seconds())
            if decision.max_holding_period is not None else None
        ),
        "confidence": decimal(decision.confidence),
        "decision_version": decision.decision_version,
    }


def normalized_risk(outcome: DecisionExecutionResult) -> dict[str, Any] | None:
    risk = outcome.risk_decision
    if risk is None:
        return None
    return {
        "status": risk.status.value,
        "requested_notional_rub": decimal(risk.requested_notional_rub),
        "approved_notional_rub": decimal(risk.approved_notional_rub),
        "allowed_loss_rub": decimal(risk.allowed_loss_rub),
        "approved_risk_rub": decimal(risk.approved_risk_rub),
        "calculated_position_size": decimal(risk.calculated_position_size),
        "reasons": tuple(sorted(risk.reason_codes)),
        "violated_limits": tuple(sorted(risk.violated_limits)),
        "policy_state": risk.policy_state.value,
        "reservation_status": risk.reservation_status.value,
        "policy_version": risk.policy_version,
        "account_equity": decimal(risk.account_equity_at_decision),
    }


def normalized_execution(fill: PaperFill | None) -> dict[str, Any] | None:
    if fill is None:
        return None
    return {
        "side": fill.action.value,
        "quantity": decimal(fill.quantity),
        "requested_fraction": decimal(fill.requested_fraction),
        "market_price_usdt": decimal(fill.market_price_usdt),
        "execution_price_usdt": decimal(fill.execution_price_usdt),
        "rub_per_usdt": decimal(fill.rub_per_usdt),
        "fee_rub": decimal(fill.fee_rub),
        "spread": decimal(fill.spread),
        "spread_cost_rub": decimal(fill.spread_cost_rub),
        "slippage_cost_rub": decimal(fill.slippage_cost_rub),
        "execution_data_source": fill.execution_data_source,
        "execution_snapshot_timestamp": fill.execution_snapshot_timestamp,
        "balance_before": decimal(fill.balance_before),
        "balance_after": decimal(fill.balance_after),
        "realized_gross_pnl_rub": decimal(fill.realized_pnl_rub),
        "realized_net_pnl_rub": decimal(fill.realized_pnl_rub - fill.fee_rub),
        "fill_status": fill.fill_status,
    }


def ordered_events(events: Iterable[dict[str, Any]]) -> tuple[dict[str, Any], ...]:
    values = sorted(
        events,
        key=lambda item: (str(item["as_of"]), item["symbol"], item["event_order"]),
    )
    return tuple(canonical_value(item) for item in values)


def semantic_fingerprint(value: Any) -> str:
    return fingerprint(value)
