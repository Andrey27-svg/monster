from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Sequence
from datetime import datetime

from monster.market.models import Candle, MarketEvent, Symbol, Timeframe
from monster.market.venue import (
    ExchangeVenue,
    VenueCandle,
    VenueMarketEvent,
    VenueOrderBookSnapshot,
)


class MarketDataProvider(ABC):
    @abstractmethod
    def stream(self, symbols: Sequence[Symbol]) -> AsyncIterator[MarketEvent]:
        """Yield normalized public market updates until cancelled."""
        raise NotImplementedError

    @abstractmethod
    async def fetch_candles(
        self,
        symbol: Symbol,
        timeframe: Timeframe,
        *,
        limit: int,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> list[Candle]:
        """Fetch a bounded chronological candle range from the public REST API."""
        raise NotImplementedError


class PublicMarketDataProvider(ABC):
    """Venue-aware, public-market-data-only exchange boundary."""

    venue: ExchangeVenue

    @abstractmethod
    def stream(self, symbols: Sequence[Symbol]) -> AsyncIterator[VenueMarketEvent]:
        raise NotImplementedError

    @abstractmethod
    async def historical_klines(
        self,
        symbol: Symbol,
        timeframe: Timeframe,
        *,
        limit: int,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> list[VenueCandle]:
        raise NotImplementedError

    @abstractmethod
    async def get_orderbook_snapshot(
        self, symbol: Symbol, *, depth: int
    ) -> VenueOrderBookSnapshot:
        raise NotImplementedError


class LegacyMarketDataProviderAdapter(MarketDataProvider):
    """Keeps the pre-6.75 analytical contract byte-for-byte venue agnostic."""

    def __init__(self, provider: PublicMarketDataProvider) -> None:
        self.provider = provider

    @property
    def connected(self) -> bool:
        return bool(getattr(self.provider, "connected", False))

    @property
    def reconnect_count(self) -> int:
        return int(getattr(self.provider, "reconnect_count", 0))

    @property
    def error_count(self) -> int:
        return int(getattr(self.provider, "error_count", 0))

    async def stream(self, symbols: Sequence[Symbol]) -> AsyncIterator[MarketEvent]:
        async for event in self.provider.stream(symbols):
            if isinstance(event, VenueOrderBookSnapshot):
                continue
            yield event.to_legacy()

    async def fetch_candles(
        self,
        symbol: Symbol,
        timeframe: Timeframe,
        *,
        limit: int,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> list[Candle]:
        candles = await self.provider.historical_klines(
            symbol,
            timeframe,
            limit=limit,
            start_time=start_time,
            end_time=end_time,
        )
        return [candle.to_legacy() for candle in candles]
