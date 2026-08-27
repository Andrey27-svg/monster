from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence

from monster.features.models import FeatureState
from monster.features.service import FeatureService
from monster.market.models import Symbol, Timeframe
from monster.market.observer import MarketObserver
from monster.market.repository import CandleRepository
from monster.paper.errors import PaperValidationError
from monster.paper.models import PriceQuote


class MonsterMarketPriceProvider:
    """Adapts normalized Monster candles/features; never calls an exchange order API."""

    def __init__(
        self,
        repository: CandleRepository,
        features: FeatureService,
        observer: MarketObserver,
        database_available: Callable[[], bool],
        symbols: Sequence[Symbol],
    ) -> None:
        self._repository = repository
        self._features = features
        self._observer = observer
        self._database_available = database_available
        self._symbols = tuple(symbols)

    async def get_quote(self, symbol: Symbol) -> PriceQuote:
        candle = await self._repository.get_last_closed(symbol, Timeframe.ONE_MINUTE)
        if candle is None:
            raise PaperValidationError("closed market candle unavailable")
        snapshots = await asyncio.gather(
            *(self._features.latest(item) for item in self._symbols)
        )
        analytically_ready = (
            self._database_available()
            and self._observer.connected
            and not self._observer.candle_service.unresolved_gaps
            and all(
                snapshot.data_quality.state is FeatureState.READY
                and snapshot.data_quality.is_fresh
                and snapshot.features is not None
                for snapshot in snapshots
            )
        )
        return PriceQuote(
            symbol=symbol,
            price_usdt=candle.close,
            as_of=candle.close_time,
            analytical_ready=analytically_ready,
        )
