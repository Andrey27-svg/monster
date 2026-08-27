from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from monster.features.models import FeatureSnapshot
from monster.strategy_research.models import ResearchAction, SharedExitConfig


def initial_stop(snapshot: FeatureSnapshot, config: SharedExitConfig) -> Decimal | None:
    if snapshot.features is None:
        return None
    features = snapshot.features
    close = Decimal(str(features.market_structure.current_close))
    atr = Decimal(str(features.volatility.atr_14))
    recent_low = Decimal(str(features.market_structure.recent_20_low))
    stop = max(
        close - config.stop_atr_multiple * atr,
        recent_low - config.recent_low_atr_buffer * atr,
    )
    return stop if Decimal("0") < stop < close else None


def shared_exit_decision(*, current_price: Decimal, entry_price: Decimal,
                         stop_price: Decimal, opened_at: datetime,
                         as_of: datetime, partial_taken: bool,
                         config: SharedExitConfig) -> tuple[ResearchAction, str] | None:
    risk = entry_price - stop_price
    if risk <= 0:
        return ResearchAction.CLOSE, "INVALID_INITIAL_RISK"
    if current_price <= stop_price:
        return ResearchAction.CLOSE, "STOP_LOSS"
    if as_of - opened_at >= timedelta(minutes=config.max_holding_minutes):
        return ResearchAction.CLOSE, "MAX_HOLD"
    if current_price >= entry_price + config.full_reward_risk * risk:
        return ResearchAction.CLOSE, "FULL_TARGET_2R"
    if not partial_taken and current_price >= entry_price + config.partial_reward_risk * risk:
        return ResearchAction.PARTIAL_CLOSE, "PARTIAL_TARGET_1R"
    return None
