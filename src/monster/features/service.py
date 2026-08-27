from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from monster.features.calculator import FeatureCalculator
from monster.features.models import FeatureSnapshot
from monster.market.models import Symbol, Timeframe
from monster.market.repository import CandleRepository


class FeatureService:
    def __init__(
        self,
        repository: CandleRepository,
        calculator: FeatureCalculator,
        *,
        history_limit: int = 500,
        source: str | None = None,
    ) -> None:
        self._repository = repository
        self._calculator = calculator
        self._history_limit = history_limit
        self._source = source
        self._latest: dict[Symbol, FeatureSnapshot] = {}
        self._lock = asyncio.Lock()

    async def refresh(
        self,
        symbol: Symbol,
        timeframe: Timeframe = Timeframe.ONE_MINUTE,
        *,
        as_of: datetime | None = None,
    ) -> FeatureSnapshot:
        candles = await self._repository.get_latest(
            symbol, timeframe, limit=self._history_limit + 1, source=self._source
        )
        closed = [candle for candle in candles if candle.is_closed][-self._history_limit :]
        snapshot = self._calculator.calculate(
            closed,
            symbol=symbol,
            timeframe=timeframe,
            as_of=as_of,
        )
        async with self._lock:
            self._latest[symbol] = snapshot
        return snapshot

    async def refresh_all(
        self,
        symbols: tuple[Symbol, ...],
        timeframe: Timeframe = Timeframe.ONE_MINUTE,
    ) -> list[FeatureSnapshot]:
        return list(
            await asyncio.gather(
                *(self.refresh(symbol, timeframe) for symbol in symbols)
            )
        )

    def get_cached(self, symbol: Symbol) -> FeatureSnapshot | None:
        return self._latest.get(symbol)

    async def latest(
        self, symbol: Symbol, timeframe: Timeframe = Timeframe.ONE_MINUTE
    ) -> FeatureSnapshot:
        cached = self.get_cached(symbol)
        last_closed = await self._repository.get_last_closed(
            symbol, timeframe, source=self._source
        )
        if (
            cached is not None
            and last_closed is not None
            and cached.source_candle_open_time == last_closed.open_time
            and datetime.now(UTC) - cached.calculated_at < timedelta(seconds=1)
        ):
            return cached
        return await self.refresh(symbol, timeframe)

    async def snapshot_at(
        self,
        symbol: Symbol,
        as_of: datetime,
        timeframe: Timeframe = Timeframe.ONE_MINUTE,
    ) -> FeatureSnapshot:
        """Calculate an uncached no-look-ahead snapshot for a decision boundary."""
        start_time = as_of - timeframe.duration * (self._history_limit + 1)
        candles = await self._repository.get_range(
            symbol,
            timeframe,
            start_time=start_time,
            end_time=as_of + timeframe.duration,
            source=self._source,
        )
        closed = [candle for candle in candles if candle.is_closed]
        return self._calculator.calculate(
            closed[-self._history_limit :],
            symbol=symbol,
            timeframe=timeframe,
            as_of=as_of,
        )
