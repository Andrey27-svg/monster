from __future__ import annotations

from typing import Protocol

from monster.market.models import Symbol
from monster.paper.models import PriceQuote
from monster.paper.orderbook import OrderBookSnapshot


class PaperMarketPriceProvider(Protocol):
    async def get_quote(self, symbol: Symbol) -> PriceQuote: ...


class MarketExecutionDataProvider(Protocol):
    async def get_order_book(self, symbol: Symbol) -> OrderBookSnapshot: ...
