from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from monster.regime.models import ShockState, SystemicShockSnapshot
from monster.risk.models import RiskAction


class ShockRiskOverlayResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    base_approved_notional: Decimal = Field(ge=0)
    overlaid_approved_notional: Decimal = Field(ge=0)
    state: ShockState
    risk_reducing_action: bool
    enforcement_enabled: bool = False


class ShockRiskOverlay:
    """Disabled Phase 7.0 extension point; mathematically cannot add risk."""

    def apply(
        self,
        approved_notional: Decimal,
        *,
        action: RiskAction,
        shock: SystemicShockSnapshot,
        enforcement_enabled: bool = False,
    ) -> ShockRiskOverlayResult:
        if approved_notional < 0:
            raise ValueError("approved notional cannot be negative")
        reducing = action in {RiskAction.CLOSE, RiskAction.PARTIAL_CLOSE}
        if not enforcement_enabled or reducing:
            overlaid = approved_notional
        else:
            overlaid = approved_notional * Decimal(str(shock.new_risk_multiplier))
        if overlaid > approved_notional:
            raise AssertionError("systemic overlay cannot increase risk")
        return ShockRiskOverlayResult(
            base_approved_notional=approved_notional,
            overlaid_approved_notional=overlaid,
            state=shock.state,
            risk_reducing_action=reducing,
            enforcement_enabled=enforcement_enabled,
        )
