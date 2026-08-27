from __future__ import annotations

from decimal import Decimal

from monster.paper.models import AccountSnapshot, PositionSnapshot


def paper_equity_identity(
    account: AccountSnapshot, positions: tuple[PositionSnapshot, ...]
) -> bool:
    open_value = sum(
        (item.current_notional for item in positions if item.status.value == "open"),
        Decimal("0"),
    )
    return account.equity == account.cash_balance + account.reserved_balance + open_value


def exposure_did_not_increase(before: Decimal, after: Decimal) -> bool:
    return before >= Decimal("0") and Decimal("0") <= after <= before


def execution_within_approval(approved: Decimal, executed: Decimal) -> bool:
    return approved >= Decimal("0") and Decimal("0") <= executed <= approved
