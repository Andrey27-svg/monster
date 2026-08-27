"""Pure planning for narrowly scoped historical quantity-normalization repair."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from monster.common.fingerprint import fingerprint
from monster.financial.decimal_policy import (
    DECIMAL_POLICY_VERSION,
    QuantityNormalizationClass,
    normalize_remaining_quantity,
)
from monster.financial.instrument_metadata import metadata_for
from monster.paper.models import PaperAction, PaperFill, PositionState, PositionStatus


REPAIR_EVENT_TYPE = "FINANCIAL_QUANTITY_NORMALIZATION"
REPAIR_SOURCE = "PHASE_9_5_1B_OFFLINE_MAINTENANCE"


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class FinancialQuantityRepairPlan(FrozenModel):
    position_id: str
    symbol: str
    current_quantity: Decimal
    current_status: str
    entry_quantity: Decimal | None
    exit_quantities: tuple[Decimal, ...]
    total_exit_quantity: Decimal
    residual: Decimal | None
    quantity_step: Decimal | None
    accounting_quantum: Decimal
    rounding_error_bound: Decimal | None
    collapse_bound: Decimal | None
    normalized_quantity: Decimal | None
    classification: str
    reason: str
    residual_notional_rub: Decimal | None
    money_delta_if_repaired: Decimal | None
    pnl_delta_if_repaired: Decimal | None
    fees_delta_if_repaired: Decimal | None
    cash_delta_if_repaired: Decimal
    turnover_delta_if_repaired: Decimal
    repair_eligible: bool
    detected_at: datetime
    policy_version: str
    fingerprint: str


def plan_quantity_repair(
    position: PositionState,
    fills: tuple[PaperFill, ...],
    *,
    detected_at: datetime,
) -> FinancialQuantityRepairPlan:
    position_fills = tuple(item for item in fills if item.position_id == position.position_id)
    openings = tuple(
        item for item in position_fills
        if item.action is PaperAction.OPEN_LONG and item.fill_status != "REJECTED"
    )
    closes = tuple(
        item for item in position_fills
        if item.action in {PaperAction.CLOSE, PaperAction.PARTIAL_CLOSE}
        and item.fill_status != "REJECTED"
    )
    metadata = metadata_for(position.symbol)
    if len(openings) != 1:
        body = {
            "position_id": position.position_id,
            "symbol": position.symbol.value,
            "current_quantity": position.quantity,
            "current_status": position.status.value,
            "entry_quantity": None,
            "exit_quantities": tuple(item.quantity for item in closes),
            "total_exit_quantity": sum((item.quantity for item in closes), Decimal("0")),
            "residual": None,
            "quantity_step": metadata.quantity_step if metadata else None,
            "accounting_quantum": Decimal("1E-18"),
            "rounding_error_bound": None,
            "collapse_bound": None,
            "normalized_quantity": None,
            "classification": "INVALID_OPENING_EVIDENCE",
            "reason": f"expected exactly one filled opening transaction, found {len(openings)}",
            "residual_notional_rub": None,
            "money_delta_if_repaired": None,
            "pnl_delta_if_repaired": None,
            "fees_delta_if_repaired": None,
            "cash_delta_if_repaired": Decimal("0"),
            "turnover_delta_if_repaired": Decimal("0"),
            "repair_eligible": False,
            "detected_at": detected_at.astimezone(UTC),
            "policy_version": DECIMAL_POLICY_VERSION,
        }
        return FinancialQuantityRepairPlan(**body, fingerprint=fingerprint(body))

    opening = openings[0]
    normalization = normalize_remaining_quantity(
        entry_quantity=opening.quantity,
        exit_quantities=tuple(item.quantity for item in closes),
        metadata=metadata,
        full_close_expected=bool(closes and closes[-1].action is PaperAction.CLOSE),
        reference_price_usdt=position.average_entry_price,
        rub_per_usdt=opening.rub_per_usdt,
    )
    realized_expected = sum((item.realized_pnl_rub for item in closes), Decimal("0"))
    fees_expected = opening.fee_rub + sum(
        (item.fee_rub for item in closes), Decimal("0")
    )
    pnl_delta = realized_expected - position.realized_pnl
    fees_delta = fees_expected - position.fees_paid
    eligible = (
        normalization.classification is QuantityNormalizationClass.VALID_QUANTIZED_ZERO
        and position.status is PositionStatus.CLOSED
        and position.quantity == Decimal("0")
        and pnl_delta == Decimal("0")
        and fees_delta == Decimal("0")
    )
    body = {
        "position_id": position.position_id,
        "symbol": position.symbol.value,
        "current_quantity": position.quantity,
        "current_status": position.status.value,
        "entry_quantity": opening.quantity,
        "exit_quantities": tuple(item.quantity for item in closes),
        "total_exit_quantity": sum((item.quantity for item in closes), Decimal("0")),
        "residual": normalization.residual,
        "quantity_step": normalization.quantity_step,
        "accounting_quantum": normalization.accounting_quantum,
        "rounding_error_bound": normalization.rounding_error_bound,
        "collapse_bound": normalization.collapse_bound,
        "normalized_quantity": normalization.normalized_quantity,
        "classification": normalization.classification.value,
        "reason": normalization.reason,
        "residual_notional_rub": normalization.money_delta_rub,
        # Repair changes no monetary row; this is distinct from the diagnostic
        # RUB value represented by the residual.
        "money_delta_if_repaired": Decimal("0"),
        "pnl_delta_if_repaired": pnl_delta,
        "fees_delta_if_repaired": fees_delta,
        "cash_delta_if_repaired": Decimal("0"),
        "turnover_delta_if_repaired": Decimal("0"),
        "repair_eligible": eligible,
        "detected_at": detected_at.astimezone(UTC),
        "policy_version": DECIMAL_POLICY_VERSION,
    }
    return FinancialQuantityRepairPlan(**body, fingerprint=fingerprint(body))


def repair_event_values(
    plan: FinancialQuantityRepairPlan,
    *,
    session_id: str,
    applied_at: datetime,
) -> dict[str, object]:
    if not plan.repair_eligible:
        raise ValueError("position repair is not eligible")
    detail = {
        "position_id": plan.position_id,
        "symbol": plan.symbol,
        "before_quantity": str(plan.current_quantity),
        "after_quantity": "0",
        "residual": str(plan.residual),
        "quantity_step": str(plan.quantity_step),
        "accounting_quantum": str(plan.accounting_quantum),
        "rounding_error_bound": str(plan.rounding_error_bound),
        "residual_notional_rub": str(plan.residual_notional_rub),
        "money_delta_rub": str(plan.money_delta_if_repaired),
        "pnl_delta_rub": str(plan.pnl_delta_if_repaired),
        "fees_delta_rub": str(plan.fees_delta_if_repaired),
        "cash_delta_rub": "0",
        "turnover_delta_rub": "0",
        "policy_version": plan.policy_version,
        "reason": "VALID_NUMERIC_38_18_PARTITION_ROUNDING_RESIDUAL",
        "detected_at": plan.detected_at.isoformat(),
        "applied_at": applied_at.astimezone(UTC).isoformat(),
        "source": REPAIR_SOURCE,
        "plan_fingerprint": plan.fingerprint,
    }
    detail["fingerprint"] = fingerprint(detail)
    return {
        "event_key": (
            f"financial-quantity-normalization:{plan.policy_version}:{plan.position_id}"
        ),
        "session_id": session_id,
        "event_type": REPAIR_EVENT_TYPE,
        "status": "APPLIED",
        "risk_decision_id": None,
        "command_id": None,
        "detail": detail,
        "created_at": applied_at.astimezone(UTC),
    }
