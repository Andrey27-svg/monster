from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from monster.market.models import Candle, Symbol, Timeframe
from monster.market.provider import MarketDataProvider
from monster.market.repository import CandleRepository


logger = logging.getLogger(__name__)


@dataclass
class CandleMetrics:
    events: int = 0
    stale_events: int = 0
    detected_gaps: int = 0
    recovered_gaps: int = 0
    errors: int = 0


class CandleService:
    def __init__(
        self,
        repository: CandleRepository,
        provider: MarketDataProvider,
        *,
        max_age_seconds: float,
        future_tolerance_seconds: float,
        backfill_limit: int,
    ) -> None:
        self.repository = repository
        self._provider = provider
        self._max_age_seconds = max_age_seconds
        self._future_tolerance_seconds = future_tolerance_seconds
        self._backfill_limit = backfill_limit
        self.metrics = CandleMetrics()
        self.unresolved_gaps: dict[Symbol, str] = {}

    async def recover_startup(
        self, symbols: tuple[Symbol, ...], timeframe: Timeframe
    ) -> None:
        for symbol in symbols:
            try:
                last = await self.repository.get_last_closed(symbol, timeframe)
                candles = await self._provider.fetch_candles(
                    symbol, timeframe, limit=self._backfill_limit
                )
                for candle in candles:
                    self._validate_timestamp(candle)
                    await self._store_recovered(candle)
                missing = self._missing_open_times(
                    [candle for candle in candles if candle.is_closed], timeframe
                )
                if missing:
                    self.metrics.detected_gaps += 1
                    await self._recover_expected(
                        symbol,
                        timeframe,
                        set(missing),
                        reason=f"startup_backfill_missing_{len(missing)}_candles",
                    )
                else:
                    self.unresolved_gaps.pop(symbol, None)
                logger.info(
                    "Market history restored",
                    extra={
                        "symbol": symbol.value,
                        "candles": len(candles),
                        "previous_last_closed": (
                            last.open_time.isoformat() if last is not None else None
                        ),
                    },
                )
            except Exception:
                self.metrics.errors += 1
                self.unresolved_gaps[symbol] = "startup_backfill_failed"
                logger.exception("Market history restoration failed", extra={"symbol": symbol.value})

    async def process(self, candle: Candle) -> Candle | None:
        self.metrics.events += 1
        try:
            self._validate_timestamp(candle)
            if candle.is_event_stale(max_age_seconds=self._max_age_seconds):
                self.metrics.stale_events += 1
                logger.warning(
                    "Stale candle rejected",
                    extra={"symbol": candle.symbol.value, "open_time": candle.open_time},
                )
                return None

            existing = await self.repository.get_by_identity(
                candle.symbol, candle.timeframe, candle.open_time, candle.source
            )
            if existing is not None and existing.is_closed and not candle.is_closed:
                return existing

            previous = (
                await self.repository.get_last_closed(candle.symbol, candle.timeframe)
                if candle.is_closed
                else None
            )
            stored = await self.repository.upsert(candle)
            if (
                candle.is_closed
                and previous is not None
                and candle.open_time > previous.open_time + candle.timeframe.duration
            ):
                await self._recover_gap(previous, candle)
            return stored
        except Exception:
            self.metrics.errors += 1
            logger.exception(
                "Candle processing failed",
                extra={"symbol": candle.symbol.value, "open_time": candle.open_time},
            )
            return None

    def _validate_timestamp(self, candle: Candle) -> None:
        now = datetime.now(UTC)
        if candle.is_unreasonably_future(
            now=now, tolerance_seconds=self._future_tolerance_seconds
        ) or candle.open_time > now + timedelta(seconds=self._future_tolerance_seconds):
            raise ValueError("candle timestamp is unreasonably far in the future")

    async def _recover_gap(self, previous: Candle, current: Candle) -> None:
        duration = current.timeframe.duration
        missing_count = int((current.open_time - previous.open_time) / duration) - 1
        if missing_count <= 0:
            return
        self.metrics.detected_gaps += 1
        logger.warning(
            "Closed candle gap detected",
            extra={
                "symbol": current.symbol.value,
                "missing_candles": missing_count,
                "after": previous.open_time.isoformat(),
                "before": current.open_time.isoformat(),
            },
        )
        if missing_count > 1000:
            self.unresolved_gaps[current.symbol] = f"missing_{missing_count}_candles"
            return
        expected = {
            previous.open_time + duration * offset
            for offset in range(1, missing_count + 1)
        }
        await self._recover_expected(
            current.symbol,
            current.timeframe,
            expected,
            reason=f"missing_{missing_count}_candles",
        )

    async def _recover_expected(
        self,
        symbol: Symbol,
        timeframe: Timeframe,
        expected: set[datetime],
        *,
        reason: str,
    ) -> None:
        self.unresolved_gaps[symbol] = reason
        if not expected or len(expected) > 1000:
            return
        try:
            recovered = await self._provider.fetch_candles(
                symbol,
                timeframe,
                limit=len(expected),
                start_time=min(expected),
                end_time=max(expected) + timeframe.duration - timedelta(milliseconds=1),
            )
            recovered_times: set[datetime] = set()
            for candle in recovered:
                self._validate_timestamp(candle)
                if candle.is_closed and candle.open_time in expected:
                    await self._store_recovered(candle)
                    recovered_times.add(candle.open_time)
            if recovered_times == expected:
                self.metrics.recovered_gaps += 1
                self.unresolved_gaps.pop(symbol, None)
                logger.info(
                    "Closed candle gap recovered",
                    extra={"symbol": symbol.value, "candles": len(expected)},
                )
        except Exception:
            self.metrics.errors += 1
            logger.exception("Closed candle gap recovery failed", extra={"symbol": symbol.value})

    @staticmethod
    def _missing_open_times(
        candles: list[Candle], timeframe: Timeframe
    ) -> list[datetime]:
        if len(candles) < 2:
            return []
        actual = {candle.open_time for candle in candles}
        cursor = min(actual)
        end = max(actual)
        missing: list[datetime] = []
        while cursor < end:
            cursor += timeframe.duration
            if cursor not in actual:
                missing.append(cursor)
        return missing

    async def _store_recovered(self, candle: Candle) -> Candle:
        """Never silently rewrite an already trusted closed historical candle."""
        existing = await self.repository.get_by_identity(
            candle.symbol, candle.timeframe, candle.open_time, candle.source
        )
        if existing is not None and existing.is_closed:
            market_fields = (
                "close_time", "open", "high", "low", "close", "volume",
                "quote_volume", "number_of_trades",
            )
            if any(getattr(existing, name) != getattr(candle, name) for name in market_fields):
                raise ValueError(
                    f"trusted candle conflict: {candle.symbol.value} {candle.open_time.isoformat()}"
                )
            return existing
        return await self.repository.upsert(candle)
