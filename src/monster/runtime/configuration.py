from __future__ import annotations

from monster.common.config import Settings
from monster.common.fingerprint import fingerprint


def critical_config_fingerprint(settings: Settings) -> str:
    """Fingerprint semantics that must match before automatic recovery."""
    return fingerprint(
        {
            "market_symbols": [item.value for item in settings.market_symbols],
            "database_required": settings.database_required,
            "risk_policy_version": settings.risk_policy_version,
            "decision_version": settings.decision_version,
            "paper_execution": {
                "fee_bps": settings.paper_fee_bps,
                "spread_bps": settings.paper_spread_bps,
                "slippage_bps": settings.paper_slippage_bps,
                "rub_per_usdt": settings.paper_rub_per_usdt,
            },
            "regime_enabled": settings.regime_enabled,
            "multi_exchange_enabled": settings.multi_exchange_enabled,
        }
    )
