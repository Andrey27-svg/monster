from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from monster.common.fingerprint import fingerprint
from monster.market.models import Symbol
from monster.risk.exposure import build_exposure_snapshot
from monster.risk.models import (
    RiskEvaluationContext, RiskPortfolioSnapshot, RiskPosition, RiskRequest,
    TradeDirection, TradeIntent,
)
from monster.risk.policy import RiskPolicy


@dataclass(frozen=True)
class ResearchRiskPosition:
    position_id: str
    thesis_id: str
    symbol: Symbol
    notional_rub: Decimal
    quantity: Decimal


@dataclass(frozen=True)
class ResearchRiskState:
    account_id: str
    as_of: datetime
    equity: Decimal
    cash: Decimal
    realized_pnl: Decimal
    total_fees: Decimal
    daily_net_pnl: Decimal
    high_water_mark: Decimal
    risk_day_start_equity: Decimal
    positions: tuple[ResearchRiskPosition, ...]


class ResearchRiskAdapter:
    """Pure adapter around the existing immutable RiskPolicy contract."""

    def __init__(self, policy: RiskPolicy, *, rub_per_usdt: Decimal,
                 requested_notional_rub: Decimal) -> None:
        self.policy = policy
        self.rub_per_usdt = rub_per_usdt
        self.requested_notional_rub = requested_notional_rub

    @property
    def config_fingerprint(self) -> str:
        return self.policy.config_fingerprint

    def evaluate_open(self, *, strategy_id: str, symbol: Symbol,
                      entry_price: Decimal, stop_price: Decimal,
                      state: ResearchRiskState):
        portfolio = RiskPortfolioSnapshot(
            account_id=state.account_id, as_of=state.as_of,
            account_updated_at=state.as_of, equity=state.equity,
            cash=state.cash, realized_pnl=state.realized_pnl,
            total_fees=state.total_fees, daily_net_pnl=state.daily_net_pnl,
            positions=tuple(RiskPosition(
                position_id=item.position_id, thesis_id=item.thesis_id,
                symbol=item.symbol, notional_rub=item.notional_rub,
                quantity=item.quantity,
            ) for item in state.positions),
        )
        drawdown = max(Decimal("0"), (state.high_water_mark - state.equity) / state.high_water_mark)
        policy_state = self.policy.policy_state(
            drawdown_pct=drawdown, daily_net_pnl=state.daily_net_pnl,
            risk_day_start_equity=state.risk_day_start_equity,
        )
        exposure = build_exposure_snapshot(
            portfolio, (), self.policy.config.correlated_clusters
        )
        thesis_id = f"{strategy_id}:{symbol.value}:{state.as_of.isoformat()}"
        intent_id = fingerprint({"thesis_id": thesis_id, "entry": entry_price})[:36]
        request = RiskRequest(
            intent=TradeIntent(
                intent_id=intent_id, thesis_id=thesis_id, symbol=symbol,
                direction=TradeDirection.LONG, entry_reference_price=entry_price,
                stop_price=stop_price, created_at=state.as_of,
            ),
            requested_notional_rub=self.requested_notional_rub,
            rub_per_usdt=self.rub_per_usdt,
        )
        context = RiskEvaluationContext(
            portfolio=portfolio, exposure=exposure,
            high_water_mark=state.high_water_mark,
            risk_day_start_equity=state.risk_day_start_equity,
            drawdown_pct=drawdown, policy_state=policy_state,
            evaluated_at=state.as_of,
        )
        return thesis_id, self.policy.evaluate(request, context)
