from __future__ import annotations

from datetime import timedelta

from monster.common.config import Settings
from monster.decision.policy import BaselineDecisionPolicy, DecisionPolicyConfig


def decision_policy_from_settings(settings: Settings) -> BaselineDecisionPolicy:
    return BaselineDecisionPolicy(
        DecisionPolicyConfig(
            version=settings.decision_version,
            minimum_return_5m=settings.decision_minimum_return_5m,
            minimum_return_15m=settings.decision_minimum_return_15m,
            minimum_momentum_15m_pct=settings.decision_minimum_momentum_15m_pct,
            minimum_ema_20_vs_50=settings.decision_minimum_ema_20_vs_50,
            minimum_distance_from_sma_20=(
                settings.decision_minimum_distance_from_sma_20
            ),
            minimum_distance_from_sma_50=(
                settings.decision_minimum_distance_from_sma_50
            ),
            minimum_volume_ratio=settings.decision_minimum_volume_ratio,
            minimum_volume_zscore=settings.decision_minimum_volume_zscore,
            maximum_realized_volatility_60m=(
                settings.decision_maximum_realized_volatility_60m
            ),
            maximum_atr_pct=settings.decision_maximum_atr_pct,
            minimum_rsi=settings.decision_minimum_rsi,
            maximum_rsi=settings.decision_maximum_rsi,
            minimum_bollinger_position=(
                settings.decision_minimum_bollinger_position
            ),
            maximum_bollinger_position=(
                settings.decision_maximum_bollinger_position
            ),
            maximum_distance_from_sma_20=(
                settings.decision_maximum_distance_from_sma_20
            ),
            minimum_confirmations=settings.decision_minimum_confirmations,
            stop_atr_multiple=settings.decision_stop_atr_multiple,
            support_buffer_atr=settings.decision_support_buffer_atr,
            take_profit_reward_risk=settings.decision_take_profit_reward_risk,
            partial_close_reward_risk=(
                settings.decision_partial_close_reward_risk
            ),
            partial_close_fraction=settings.decision_partial_close_fraction,
            max_holding_period=timedelta(
                minutes=settings.decision_max_holding_minutes
            ),
            opposite_momentum_15m_pct=(
                settings.decision_opposite_momentum_15m_pct
            ),
            maximum_price_snapshot_deviation_pct=(
                settings.decision_maximum_price_snapshot_deviation_pct
            ),
        )
    )
