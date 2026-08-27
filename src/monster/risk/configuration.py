from __future__ import annotations

from monster.common.config import Settings
from monster.risk.policy import RiskPolicy, RiskPolicyConfig


def risk_policy_from_settings(settings: Settings) -> RiskPolicy:
    return RiskPolicy(
        RiskPolicyConfig(
            version=settings.risk_policy_version,
            max_risk_per_thesis_pct=settings.risk_max_risk_per_thesis_pct,
            max_notional_per_position_pct=settings.risk_max_notional_per_position_pct,
            max_symbol_exposure_pct=settings.risk_max_symbol_exposure_pct,
            max_total_exposure_pct=settings.risk_max_total_exposure_pct,
            max_correlated_cluster_exposure_pct=(
                settings.risk_max_correlated_cluster_exposure_pct
            ),
            max_daily_loss_pct=settings.risk_max_daily_loss_pct,
            reduced_drawdown_pct=settings.risk_reduced_drawdown_pct,
            max_drawdown_pct=settings.risk_max_drawdown_pct,
            reduced_size_multiplier=settings.risk_reduced_size_multiplier,
            max_open_positions=settings.risk_max_open_positions,
            minimum_cash_reserve_pct=settings.risk_minimum_cash_reserve_pct,
            estimated_execution_cost_bps=(
                settings.risk_estimated_execution_cost_bps
            ),
            account_snapshot_max_age_seconds=(
                settings.risk_account_snapshot_max_age_seconds
            ),
        )
    )
