from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from monster.market.models import Symbol
from monster.paper.execution import ExecutionCostModel, FixedRubUsdtConverter
from monster.paper.models import PriceQuote
from monster.paper.orderbook import OrderBookLevel, OrderBookSnapshot
from monster.paper.repository import InMemoryPaperRepository
from monster.paper.service import PaperExchange


class FakePaperPriceProvider:
    def __init__(
        self,
        price: Decimal = Decimal("100"),
        *,
        analytical_ready: bool = True,
        age_seconds: int = 0,
    ) -> None:
        self.price = price
        self.analytical_ready = analytical_ready
        self.age_seconds = age_seconds

    async def get_quote(self, symbol: Symbol) -> PriceQuote:
        return PriceQuote(
            symbol=symbol,
            price_usdt=self.price,
            as_of=datetime.now(UTC) - timedelta(seconds=self.age_seconds),
            analytical_ready=self.analytical_ready,
        )


class FakeExecutionDataProvider:
    def __init__(self, snapshot: OrderBookSnapshot) -> None:
        self.snapshot = snapshot

    async def get_order_book(self, symbol: Symbol) -> OrderBookSnapshot:
        return self.snapshot.model_copy(update={"symbol": symbol})


def make_order_book(
    *,
    symbol: Symbol = Symbol.SOL_USDT,
    bids: tuple[tuple[str, str], ...] = (("99", "1"), ("98", "2")),
    asks: tuple[tuple[str, str], ...] = (("101", "1"), ("102", "2")),
    age_seconds: int = 0,
) -> OrderBookSnapshot:
    return OrderBookSnapshot(
        symbol=symbol,
        timestamp=datetime.now(UTC) - timedelta(seconds=age_seconds),
        bids=tuple(OrderBookLevel(price=price, quantity=quantity) for price, quantity in bids),
        asks=tuple(OrderBookLevel(price=price, quantity=quantity) for price, quantity in asks),
        source="synthetic_depth",
        last_update_id=42,
    )


async def make_exchange(
    *,
    provider: FakePaperPriceProvider | None = None,
    repository=None,
    execution_provider=None,
    rub_per_usdt: Decimal = Decimal("80"),
    starting_balance: Decimal = Decimal("1000"),
    fallback_enabled: bool = False,
) -> tuple[PaperExchange, FakePaperPriceProvider]:
    prices = provider or FakePaperPriceProvider()
    exchange = PaperExchange(
        repository or InMemoryPaperRepository(),
        prices,
        ExecutionCostModel(
            fee_bps=Decimal("10"),
            spread_bps=Decimal("5"),
            slippage_bps=Decimal("5"),
        ),
        FixedRubUsdtConverter(rub_per_usdt),
        starting_balance=starting_balance,
        max_price_age_seconds=Decimal("120"),
        execution_data_provider=execution_provider,
        max_order_book_age_seconds=Decimal("2"),
        fallback_enabled=fallback_enabled or execution_provider is None,
    )
    await exchange.initialize()
    return exchange, prices
