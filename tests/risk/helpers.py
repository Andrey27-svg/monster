from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from monster.market.models import Symbol
from monster.risk.models import (
    RiskAction,
    RiskPortfolioSnapshot,
    RiskPosition,
    RiskRequest,
    TradeIntent,
)
from monster.risk.policy import RiskPolicy, RiskPolicyConfig
from monster.risk.service import InMemoryRiskRepository, RiskService


NOW = datetime(2026, 8, 10, 8, 0, tzinfo=UTC)


class MutablePortfolioProvider:
    def __init__(self, portfolio: RiskPortfolioSnapshot) -> None:
        self.portfolio = portfolio

    async def snapshot(self) -> RiskPortfolioSnapshot:
        return self.portfolio


def make_position(
    *,
    position_id: str = "position-1",
    thesis_id: str | None = "existing-thesis",
    symbol: Symbol = Symbol.BTC_USDT,
    notional: str = "100",
    quantity: str = "1",
) -> RiskPosition:
    return RiskPosition(
        position_id=position_id,
        thesis_id=thesis_id,
        symbol=symbol,
        notional_rub=Decimal(notional),
        quantity=Decimal(quantity),
    )


def make_portfolio(
    *,
    equity: str = "1000",
    cash: str = "1000",
    daily_net_pnl: str = "0",
    positions: tuple[RiskPosition, ...] = (),
    as_of: datetime = NOW,
    account_id: str = "paper-main",
) -> RiskPortfolioSnapshot:
    return RiskPortfolioSnapshot(
        account_id=account_id,
        as_of=as_of,
        account_updated_at=as_of,
        equity=Decimal(equity),
        cash=Decimal(cash),
        realized_pnl=Decimal("0"),
        total_fees=Decimal("0"),
        daily_net_pnl=Decimal(daily_net_pnl),
        positions=positions,
    )


def make_request(
    *,
    intent_id: str = "intent-1",
    thesis_id: str = "thesis-1",
    symbol: Symbol = Symbol.SOL_USDT,
    requested: str = "100",
    entry: str = "100",
    stop: str | None = "90",
    action: RiskAction = RiskAction.OPEN_LONG,
    position_id: str | None = None,
    created_at: datetime = NOW,
) -> RiskRequest:
    return RiskRequest(
        intent=TradeIntent(
            intent_id=intent_id,
            thesis_id=thesis_id,
            symbol=symbol,
            requested_action=action,
            entry_reference_price=Decimal(entry),
            stop_price=Decimal(stop) if stop is not None else None,
            position_id=position_id,
            created_at=created_at,
        ),
        requested_notional_rub=Decimal(requested),
        rub_per_usdt=Decimal("80"),
    )


def liberal_policy(**updates) -> RiskPolicy:
    values = {
        "max_risk_per_thesis_pct": Decimal("0.50"),
        "max_notional_per_position_pct": Decimal("1"),
        "max_symbol_exposure_pct": Decimal("1"),
        "max_total_exposure_pct": Decimal("1"),
        "max_correlated_cluster_exposure_pct": Decimal("1"),
        "max_daily_loss_pct": Decimal("0.02"),
        "reduced_drawdown_pct": Decimal("0.50"),
        "max_drawdown_pct": Decimal("0.90"),
        "max_open_positions": 20,
        "minimum_cash_reserve_pct": Decimal("0"),
        "estimated_execution_cost_bps": Decimal("0"),
    }
    values.update(updates)
    return RiskPolicy(RiskPolicyConfig(**values))


async def make_service(
    portfolio: RiskPortfolioSnapshot,
    *,
    policy: RiskPolicy | None = None,
    repository: InMemoryRiskRepository | None = None,
) -> tuple[RiskService, MutablePortfolioProvider, InMemoryRiskRepository]:
    provider = MutablePortfolioProvider(portfolio)
    risk_repository = repository or InMemoryRiskRepository()
    service = RiskService(
        provider,
        risk_repository,
        policy or liberal_policy(),
        time_provider=lambda: NOW,
    )
    await service.initialize()
    return service, provider, risk_repository
