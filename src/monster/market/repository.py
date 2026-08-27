from __future__ import annotations

import asyncio
from datetime import datetime
from collections.abc import Sequence
from typing import Protocol

from monster.market.models import Candle, Symbol, Timeframe


class CandleRepository(Protocol):
    async def upsert(self, candle: Candle) -> Candle: ...

    async def upsert_many(self, candles: Sequence[Candle]) -> int: ...

    async def get_latest(
        self, symbol: Symbol, timeframe: Timeframe, *, limit: int, source: str | None = None
    ) -> list[Candle]: ...

    async def get_latest_closed_at(
        self,
        symbol: Symbol,
        timeframe: Timeframe,
        *,
        as_of: datetime,
        limit: int,
        source: str | None = None,
    ) -> list[Candle]: ...

    async def get_range(
        self,
        symbol: Symbol,
        timeframe: Timeframe,
        *,
        start_time: datetime,
        end_time: datetime,
        source: str | None = None,
    ) -> list[Candle]: ...

    async def get_multi_range(
        self,
        symbols: Sequence[Symbol],
        timeframe: Timeframe,
        *,
        start_time: datetime,
        end_time: datetime,
        source: str | None = None,
    ) -> list[Candle]: ...

    async def get_last_closed(
        self, symbol: Symbol, timeframe: Timeframe, *, source: str | None = None
    ) -> Candle | None: ...

    async def get_by_identity(
        self,
        symbol: Symbol,
        timeframe: Timeframe,
        open_time: datetime,
        source: str,
    ) -> Candle | None: ...


class InMemoryCandleRepository:
    def __init__(self) -> None:
        self._candles: dict[tuple[Symbol, Timeframe, datetime, str], Candle] = {}
        self._lock = asyncio.Lock()

    async def upsert(self, candle: Candle) -> Candle:
        key = (candle.symbol, candle.timeframe, candle.open_time, candle.source)
        async with self._lock:
            existing = self._candles.get(key)
            if existing is not None and existing.is_closed and not candle.is_closed:
                return existing
            now = candle.received_at
            stored = candle.model_copy(
                update={
                    "created_at": existing.created_at if existing else now,
                    "updated_at": now,
                    "is_closed": candle.is_closed or bool(existing and existing.is_closed),
                }
            )
            self._candles[key] = stored
            return stored

    async def upsert_many(self, candles: Sequence[Candle]) -> int:
        for candle in candles:
            await self.upsert(candle)
        return len(candles)

    async def get_latest(
        self, symbol: Symbol, timeframe: Timeframe, *, limit: int, source: str | None = None
    ) -> list[Candle]:
        values = sorted(
            (
                candle
                for candle in self._candles.values()
                if candle.symbol == symbol
                and candle.timeframe == timeframe
                and (source is None or candle.source == source)
            ),
            key=lambda candle: candle.open_time,
            reverse=True,
        )[:limit]
        return list(reversed(values))

    async def get_latest_closed_at(
        self,
        symbol: Symbol,
        timeframe: Timeframe,
        *,
        as_of: datetime,
        limit: int,
        source: str | None = None,
    ) -> list[Candle]:
        values = sorted(
            (
                candle
                for candle in self._candles.values()
                if candle.symbol == symbol
                and candle.timeframe == timeframe
                and candle.is_closed
                and candle.close_time <= as_of
                and candle.event_time <= as_of
                and (source is None or candle.source == source)
            ),
            key=lambda candle: candle.open_time,
            reverse=True,
        )[:limit]
        return list(reversed(values))

    async def get_range(
        self,
        symbol: Symbol,
        timeframe: Timeframe,
        *,
        start_time: datetime,
        end_time: datetime,
        source: str | None = None,
    ) -> list[Candle]:
        return sorted(
            (
                candle
                for candle in self._candles.values()
                if candle.symbol == symbol
                and candle.timeframe == timeframe
                and start_time <= candle.open_time < end_time
                and (source is None or candle.source == source)
            ),
            key=lambda candle: candle.open_time,
        )

    async def get_multi_range(
        self,
        symbols: Sequence[Symbol],
        timeframe: Timeframe,
        *,
        start_time: datetime,
        end_time: datetime,
        source: str | None = None,
    ) -> list[Candle]:
        order = {symbol: index for index, symbol in enumerate(symbols)}
        return sorted(
            (
                candle
                for candle in self._candles.values()
                if candle.symbol in order
                and candle.timeframe == timeframe
                and start_time <= candle.open_time < end_time
                and (source is None or candle.source == source)
            ),
            key=lambda candle: (
                candle.open_time,
                order[candle.symbol],
                candle.source,
            ),
        )

    async def get_last_closed(
        self, symbol: Symbol, timeframe: Timeframe, *, source: str | None = None
    ) -> Candle | None:
        candles = await self.get_latest(
            symbol, timeframe, limit=len(self._candles) or 1, source=source
        )
        return next((candle for candle in reversed(candles) if candle.is_closed), None)

    async def get_by_identity(
        self,
        symbol: Symbol,
        timeframe: Timeframe,
        open_time: datetime,
        source: str,
    ) -> Candle | None:
        return self._candles.get((symbol, timeframe, open_time, source))
