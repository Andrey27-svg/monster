from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from monster.market.models import Candle, MarketEvent, Symbol, Timeframe
from monster.market.provider import MarketDataProvider


def make_candle(
    symbol: Symbol = Symbol.BTC_USDT,
    *,
    open_time: datetime | None = None,
    close: str = "101",
    is_closed: bool = True,
    event_time: datetime | None = None,
) -> Candle:
    opened = open_time or datetime(2026, 8, 9, 12, 0, tzinfo=UTC)
    observed = event_time or datetime.now(UTC)
    return Candle(
        symbol=symbol,
        timeframe=Timeframe.ONE_MINUTE,
        open_time=opened,
        close_time=opened + timedelta(minutes=1) - timedelta(milliseconds=1),
        open=Decimal("100"),
        high=Decimal("105"),
        low=Decimal("95"),
        close=Decimal(close),
        volume=Decimal("12.5"),
        quote_volume=Decimal("1260"),
        number_of_trades=42,
        is_closed=is_closed,
        source="binance",
        event_time=observed,
        received_at=observed,
    )


class FakeProvider(MarketDataProvider):
    def __init__(
        self,
        *,
        events: list[MarketEvent] | None = None,
        backfill: dict[Symbol, list[Candle]] | None = None,
    ) -> None:
        self.events = events or []
        self.backfill = backfill or {}
        self.fetch_calls: list[dict[str, object]] = []
        self.connected = False
        self.reconnect_count = 0
        self.error_count = 0

    async def stream(self, symbols: Sequence[Symbol]) -> AsyncIterator[MarketEvent]:
        self.connected = True
        try:
            for event in self.events:
                yield event
        finally:
            self.connected = False

    async def fetch_candles(
        self,
        symbol: Symbol,
        timeframe: Timeframe,
        *,
        limit: int,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> list[Candle]:
        self.fetch_calls.append(
            {
                "symbol": symbol,
                "timeframe": timeframe,
                "limit": limit,
                "start_time": start_time,
                "end_time": end_time,
            }
        )
        candles = self.backfill.get(symbol, [])
        if start_time is not None:
            candles = [candle for candle in candles if candle.open_time >= start_time]
        if end_time is not None:
            candles = [candle for candle in candles if candle.open_time <= end_time]
        return candles[:limit]
