"""Short paper-only Risk Engine smoke using current public Binance data."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from monster.common.config import get_settings
from monster.market.binance import BinanceMarketDataProvider
from monster.market.models import Symbol, Timeframe
from monster.paper.binance import BinanceOrderBookProvider
from monster.paper.execution import ExecutionCostModel, FixedRubUsdtConverter
from monster.paper.models import PriceQuote
from monster.paper.repository import InMemoryPaperRepository
from monster.paper.service import PaperExchange
from monster.risk.exposure import PaperRiskPortfolioProvider
from monster.risk.models import (
    RiskControlledOpenRequest,
    RiskRequest,
    TradeIntent,
)
from monster.risk.policy import RiskPolicy, RiskPolicyConfig
from monster.risk.service import (
    InMemoryRiskRepository,
    RiskControlledPaperService,
    RiskService,
)


class CurrentQuoteProvider:
    def __init__(self, symbol: Symbol, price: Decimal) -> None:
        self._symbol = symbol
        self._price = price

    async def get_quote(self, symbol: Symbol) -> PriceQuote:
        if symbol is not self._symbol:
            raise ValueError("smoke quote is available for one symbol only")
        return PriceQuote(
            symbol=symbol,
            price_usdt=self._price,
            as_of=datetime.now(UTC),
            analytical_ready=True,
        )


async def main() -> None:
    settings = get_settings()
    symbol = Symbol.SOL_USDT
    market = BinanceMarketDataProvider(
        settings.market_data_ws_url,
        settings.market_data_rest_url,
    )
    candles = await market.fetch_candles(symbol, Timeframe.ONE_MINUTE, limit=2)
    reference_price = candles[-1].close
    paper_repository = InMemoryPaperRepository()
    paper = PaperExchange(
        paper_repository,
        CurrentQuoteProvider(symbol, reference_price),
        ExecutionCostModel(
            fee_bps=settings.paper_fee_bps,
            spread_bps=settings.paper_spread_bps,
            slippage_bps=settings.paper_slippage_bps,
            adverse_buffer_bps=settings.paper_adverse_buffer_bps,
        ),
        FixedRubUsdtConverter(settings.paper_rub_per_usdt),
        starting_balance=settings.paper_starting_balance_rub,
        max_price_age_seconds=settings.paper_max_price_age_seconds,
        execution_data_provider=BinanceOrderBookProvider(
            settings.market_data_rest_url,
            depth_limit=settings.paper_order_book_depth_limit,
        ),
        max_order_book_age_seconds=settings.paper_order_book_max_age_seconds,
        fallback_enabled=False,
    )
    await paper.initialize()
    policy = RiskPolicy(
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
            estimated_execution_cost_bps=settings.risk_estimated_execution_cost_bps,
            account_snapshot_max_age_seconds=(
                settings.risk_account_snapshot_max_age_seconds
            ),
        )
    )
    risk_repository = InMemoryRiskRepository()
    risk = RiskService(
        PaperRiskPortfolioProvider(paper, paper_repository),
        risk_repository,
        policy,
    )
    await risk.initialize()
    thesis_id = f"SMOKE-SOL-{uuid4()}"
    now = datetime.now(UTC)

    def request(intent_id: str) -> RiskRequest:
        return RiskRequest(
            intent=TradeIntent(
                intent_id=intent_id,
                thesis_id=thesis_id,
                symbol=symbol,
                entry_reference_price=reference_price,
                stop_price=reference_price * Decimal("0.5"),
                created_at=now,
            ),
            requested_notional_rub=Decimal("100"),
            rub_per_usdt=settings.paper_rub_per_usdt,
        )

    first_request = request(f"intent-{uuid4()}")
    command_id = f"command-{uuid4()}"
    hypothetical = await risk.evaluate(first_request)
    controlled = RiskControlledPaperService(risk, paper, paper_repository)
    executed = await controlled.open(
        RiskControlledOpenRequest(
            command_id=command_id,
            risk_request=first_request,
        )
    )
    retry = await controlled.open(
        RiskControlledOpenRequest(
            command_id=command_id,
            risk_request=first_request,
        )
    )
    bypass = await risk.reserve(
        request(f"intent-{uuid4()}"),
        paper_command_id=f"command-{uuid4()}",
    )
    report = {
        "market": {
            "symbol": symbol.value,
            "reference_price": str(reference_price),
            "candle_close_time": candles[-1].close_time.isoformat(),
        },
        "hypothetical": hypothetical.model_dump(mode="json"),
        "executed": executed.model_dump(mode="json"),
        "retry_same_decision": (
            retry.decision.risk_decision_id == executed.decision.risk_decision_id
        ),
        "retry_same_fill": retry.fill == executed.fill,
        "same_thesis_second_request": bypass.decision.model_dump(mode="json"),
        "status": (await risk.status()).model_dump(mode="json"),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
