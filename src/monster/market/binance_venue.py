from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from decimal import Decimal

import httpx

from monster.market.binance import BinanceMarketDataProvider
from monster.market.models import Candle, MarketUpdate, Symbol, Timeframe
from monster.market.provider import PublicMarketDataProvider
from monster.market.venue import (
    ExchangeVenue,
    TradeSide,
    VenueCandle,
    VenueMarketEvent,
    VenueOrderBookLevel,
    VenueOrderBookSnapshot,
    VenueTrade,
    symbol_mapping,
)


class BinanceVenueMarketDataProvider(PublicMarketDataProvider):
    """Venue-aware facade over the proven Binance-only public adapter."""

    venue = ExchangeVenue.BINANCE

    def __init__(
        self,
        websocket_url: str,
        rest_url: str,
        *,
        reconnect_initial_seconds: float = 1.0,
        reconnect_max_seconds: float = 30.0,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._legacy = BinanceMarketDataProvider(
            websocket_url,
            rest_url,
            reconnect_initial_seconds=reconnect_initial_seconds,
            reconnect_max_seconds=reconnect_max_seconds,
            http_transport=http_transport,
        )
        self._rest_url = rest_url.rstrip("/")
        self._http_transport = http_transport

    @property
    def connected(self) -> bool:
        return self._legacy.connected

    @property
    def reconnect_count(self) -> int:
        return self._legacy.reconnect_count

    @property
    def error_count(self) -> int:
        return self._legacy.error_count

    async def stream(self, symbols: Sequence[Symbol]) -> AsyncIterator[VenueMarketEvent]:
        async for event in self._legacy.stream(symbols):
            yield binance_venue_event(event)

    async def historical_klines(
        self,
        symbol: Symbol,
        timeframe: Timeframe,
        *,
        limit: int,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> list[VenueCandle]:
        candles = await self._legacy.fetch_candles(
            symbol,
            timeframe,
            limit=limit,
            start_time=start_time,
            end_time=end_time,
        )
        return [VenueCandle.from_legacy(item, self.venue) for item in candles]

    async def get_orderbook_snapshot(
        self, symbol: Symbol, *, depth: int
    ) -> VenueOrderBookSnapshot:
        if not 1 <= depth <= 100:
            raise ValueError("Binance bounded depth must be between 1 and 100")
        mapping = symbol_mapping(self.venue, symbol)
        received = datetime.now(UTC)
        async with httpx.AsyncClient(
            base_url=self._rest_url,
            timeout=10.0,
            transport=self._http_transport,
        ) as client:
            response = await client.get(
                "/api/v3/depth",
                params={"symbol": mapping.native_symbol, "limit": depth},
            )
            response.raise_for_status()
            payload = response.json()
        return VenueOrderBookSnapshot(
            venue=self.venue,
            canonical_symbol=symbol,
            native_symbol=mapping.native_symbol,
            bids=_levels(payload.get("bids"), reverse=True),
            asks=_levels(payload.get("asks"), reverse=False),
            update_id=int(payload["lastUpdateId"]),
            sequence=None,
            exchange_time=received,
            received_time=received,
            source="binance_rest_depth",
        )


def _levels(raw: object, *, reverse: bool) -> tuple[VenueOrderBookLevel, ...]:
    if not isinstance(raw, list):
        raise ValueError("Binance depth levels must be a list")
    levels = tuple(
        VenueOrderBookLevel(price=Decimal(str(item[0])), quantity=Decimal(str(item[1])))
        for item in raw
    )
    return tuple(sorted(levels, key=lambda item: item.price, reverse=reverse))


def binance_venue_event(event: MarketUpdate | Candle) -> VenueTrade | VenueCandle:
    if isinstance(event, MarketUpdate):
        mapping = symbol_mapping(ExchangeVenue.BINANCE, event.symbol)
        return VenueTrade(
            venue=ExchangeVenue.BINANCE,
            canonical_symbol=event.symbol,
            native_symbol=mapping.native_symbol,
            trade_id=str(event.trade_id),
            price=event.price,
            quantity=event.quantity,
            quote_quantity=event.price * event.quantity,
            event_time=event.event_time,
            trade_time=event.event_time,
            received_time=event.received_at,
            taker_side=TradeSide.UNKNOWN,
            source="binance_ws_trade",
        )
    return VenueCandle.from_legacy(event, ExchangeVenue.BINANCE)
