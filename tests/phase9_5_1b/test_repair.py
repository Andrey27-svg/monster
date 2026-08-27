from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from monster.financial.decimal_policy import DECIMAL_POLICY_VERSION
from monster.financial.repair import (
    REPAIR_EVENT_TYPE,
    REPAIR_SOURCE,
    plan_quantity_repair,
    repair_event_values,
)
from monster.market.models import Symbol
from monster.paper.models import PaperAction, PaperFill, PositionState, PositionStatus
from monster.runtime.repository import InMemoryRuntimeRepository


NOW = datetime(2026, 8, 21, 12, tzinfo=UTC)
ROOT = Path(__file__).resolve().parents[2]


def position(
    *,
    position_id: str = "position",
    symbol: Symbol = Symbol.SOL_USDT,
    quantity: Decimal = Decimal("0"),
    status: PositionStatus = PositionStatus.CLOSED,
    realized_pnl: Decimal = Decimal("2.50"),
    fees_paid: Decimal = Decimal("0.30"),
) -> PositionState:
    return PositionState(
        position_id=position_id,
        account_id="default",
        thesis_id="thesis",
        symbol=symbol,
        opened_at=NOW,
        average_entry_price=Decimal("100"),
        quantity=quantity,
        initial_notional=Decimal("100"),
        current_notional=Decimal("0") if status is PositionStatus.CLOSED else Decimal("50"),
        realized_pnl=realized_pnl,
        fees_paid=fees_paid,
        status=status,
        closed_at=NOW if status is PositionStatus.CLOSED else None,
    )


def fill(
    transaction_id: str,
    action: PaperAction,
    quantity: str,
    *,
    position_id: str = "position",
    symbol: Symbol = Symbol.SOL_USDT,
    fee: str = "0.10",
    pnl: str = "0",
    fraction: str | None = None,
    fill_status: str = "FILLED",
) -> PaperFill:
    return PaperFill(
        transaction_id=transaction_id,
        command_id=f"command-{transaction_id}",
        account_id="default",
        position_id=position_id,
        timestamp=NOW,
        action=action,
        symbol=symbol,
        market_price_usdt=Decimal("100"),
        execution_price_usdt=Decimal("100"),
        rub_per_usdt=Decimal("80"),
        requested_notional_rub=Decimal("100") if action is PaperAction.OPEN_LONG else None,
        requested_fraction=Decimal(fraction) if fraction is not None else None,
        spread_cost_rub=Decimal("0"),
        slippage_cost_rub=Decimal("0"),
        fee_rub=Decimal(fee),
        quantity=Decimal(quantity),
        balance_before=Decimal("1000"),
        balance_after=Decimal("1000"),
        realized_pnl_rub=Decimal(pnl),
        requested_quantity=Decimal(quantity),
        filled_quantity=Decimal(quantity),
        fill_status=fill_status,
    )


def legacy_rounding_fills(
    *, position_id: str = "position", symbol: Symbol = Symbol.SOL_USDT
) -> tuple[PaperFill, ...]:
    if symbol is Symbol.BTC_USDT:
        entry = "0.000018399737987731"
        half = "0.000009199868993866"
    else:
        entry = "0.015407853402647953"
        half = "0.007703926701323977"
    return (
        fill("open", PaperAction.OPEN_LONG, entry, position_id=position_id, symbol=symbol),
        fill(
            "partial", PaperAction.PARTIAL_CLOSE, half,
            position_id=position_id, symbol=symbol, fraction="0.5",
        ),
        fill(
            "close", PaperAction.CLOSE, half,
            position_id=position_id, symbol=symbol, fee="0.10", pnl="2.50", fraction="1",
        ),
    )


@pytest.mark.parametrize("symbol", (Symbol.SOL_USDT, Symbol.BTC_USDT))
def test_confirmed_legacy_partition_rounding_is_repair_eligible(symbol):
    value = plan_quantity_repair(
        position(symbol=symbol), legacy_rounding_fills(symbol=symbol), detected_at=NOW
    )
    assert value.repair_eligible is True
    assert value.classification == "VALID_QUANTIZED_ZERO"
    assert value.residual == Decimal("-1E-18")
    assert value.normalized_quantity == Decimal("0")


def test_repair_has_zero_financial_deltas():
    value = plan_quantity_repair(position(), legacy_rounding_fills(), detected_at=NOW)
    assert value.money_delta_if_repaired == Decimal("0")
    assert value.pnl_delta_if_repaired == Decimal("0")
    assert value.fees_delta_if_repaired == Decimal("0")
    assert value.cash_delta_if_repaired == Decimal("0")
    assert value.turnover_delta_if_repaired == Decimal("0")
    assert value.residual_notional_rub != Decimal("0")


def test_money_mismatch_blocks_repair():
    value = plan_quantity_repair(
        position(realized_pnl=Decimal("2.51")), legacy_rounding_fills(), detected_at=NOW
    )
    assert value.repair_eligible is False
    assert value.pnl_delta_if_repaired == Decimal("-0.01")


def test_fee_mismatch_blocks_repair():
    value = plan_quantity_repair(
        position(fees_paid=Decimal("0.31")), legacy_rounding_fills(), detected_at=NOW
    )
    assert value.repair_eligible is False
    assert value.fees_delta_if_repaired == Decimal("-0.01")


def test_open_position_is_never_historically_repaired():
    value = plan_quantity_repair(
        position(quantity=Decimal("0.001"), status=PositionStatus.OPEN),
        legacy_rounding_fills(),
        detected_at=NOW,
    )
    assert value.repair_eligible is False


def test_missing_opening_evidence_fails_closed():
    value = plan_quantity_repair(position(), legacy_rounding_fills()[1:], detected_at=NOW)
    assert value.repair_eligible is False
    assert value.classification == "INVALID_OPENING_EVIDENCE"


def test_duplicate_opening_evidence_fails_closed():
    fills = legacy_rounding_fills()
    value = plan_quantity_repair(position(), (fills[0], *fills), detected_at=NOW)
    assert value.repair_eligible is False
    assert value.classification == "INVALID_OPENING_EVIDENCE"


def test_rejected_opening_does_not_count_as_evidence():
    rejected = fill(
        "rejected", PaperAction.OPEN_LONG, "0.015407853402647953",
        fill_status="REJECTED",
    )
    value = plan_quantity_repair(position(), (rejected, *legacy_rounding_fills()[1:]), detected_at=NOW)
    assert value.repair_eligible is False


def test_audit_event_is_complete_and_scoped():
    plan = plan_quantity_repair(position(), legacy_rounding_fills(), detected_at=NOW)
    value = repair_event_values(plan, session_id="session", applied_at=NOW)
    assert value["event_type"] == REPAIR_EVENT_TYPE
    assert value["event_key"].endswith(":position")
    assert value["detail"]["source"] == REPAIR_SOURCE
    assert value["detail"]["policy_version"] == DECIMAL_POLICY_VERSION
    assert value["detail"]["money_delta_rub"] == "0"
    assert value["detail"]["fingerprint"]


def test_noneligible_plan_cannot_create_audit_event():
    plan = plan_quantity_repair(position(), (), detected_at=NOW)
    with pytest.raises(ValueError, match="not eligible"):
        repair_event_values(plan, session_id="session", applied_at=NOW)


@pytest.mark.asyncio
async def test_append_only_audit_event_is_idempotent():
    repository = InMemoryRuntimeRepository()
    plan = plan_quantity_repair(position(), legacy_rounding_fills(), detected_at=NOW)
    event = repair_event_values(plan, session_id="session", applied_at=NOW)
    assert await repository.append_recovery_event(event) is True
    assert await repository.append_recovery_event(event) is False
    assert await repository.list_recovery_events() == [event]


def test_plan_is_deterministic_for_same_evidence():
    one = plan_quantity_repair(position(), legacy_rounding_fills(), detected_at=NOW)
    two = plan_quantity_repair(position(), legacy_rounding_fills(), detected_at=NOW)
    assert one == two
    assert one.fingerprint == two.fingerprint


def test_maintenance_script_has_no_financial_update_or_delete_statement():
    source = (ROOT / "scripts" / "repair_financial_quantization.py").read_text(encoding="utf-8")
    lowered = source.lower()
    assert "update paper_" not in lowered
    assert "delete from" not in lowered
    assert "financial_rows_changed\": 0" in source


def test_maintenance_script_requires_exact_two_confirmations():
    source = (ROOT / "scripts" / "repair_financial_quantization.py").read_text(encoding="utf-8")
    assert "confirmed != tuple(sorted(TARGET_POSITION_IDS))" in source
    assert "port 8000 is in use" in source

