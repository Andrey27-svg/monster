from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


BPS = Decimal("10000")


@dataclass(frozen=True)
class SizingResult:
    price_risk_fraction: Decimal
    total_risk_fraction: Decimal
    allowed_loss_rub: Decimal
    remaining_loss_capacity_rub: Decimal
    risk_sized_notional_rub: Decimal


def calculate_risk_sized_notional(
    *,
    equity: Decimal,
    risk_per_thesis_pct: Decimal,
    entry_price: Decimal,
    stop_price: Decimal,
    estimated_execution_cost_bps: Decimal,
    existing_thesis_risk_rub: Decimal,
) -> SizingResult:
    price_risk_fraction = abs(entry_price - stop_price) / entry_price
    cost_fraction = estimated_execution_cost_bps / BPS
    total_risk_fraction = price_risk_fraction + cost_fraction
    allowed_loss = equity * risk_per_thesis_pct
    remaining = max(Decimal("0"), allowed_loss - existing_thesis_risk_rub)
    notional = remaining / total_risk_fraction if total_risk_fraction > 0 else Decimal("0")
    return SizingResult(
        price_risk_fraction=price_risk_fraction,
        total_risk_fraction=total_risk_fraction,
        allowed_loss_rub=allowed_loss,
        remaining_loss_capacity_rub=remaining,
        risk_sized_notional_rub=notional,
    )
