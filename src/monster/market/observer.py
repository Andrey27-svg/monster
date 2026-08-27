from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Sequence

from monster.market.candles import CandleService
from monster.market.diagnostics import TradeDiagnostics
from monster.market.models import Candle, MarketEvent, MarketUpdate, Symbol, Timeframe
from monster.market.provider import MarketDataProvider


logger = logging.getLogger(__name__)


class MarketObserver:
    def __init__(
        self,
        provider: MarketDataProvider,
        candle_service: CandleService,
        symbols: Sequence[Symbol],
        *,
        max_age_seconds: float,
    ) -> None:
        self._provider = provider
        self.candle_service = candle_service
        self._symbols = tuple(symbols)
        self._max_age_seconds = max_age_seconds
        self._latest: dict[Symbol, MarketUpdate] = {}
        self._subscribers: set[asyncio.Queue[MarketUpdate]] = set()
        self._event_subscribers: set[asyncio.Queue[MarketEvent]] = set()
        self._closed_candle_subscribers: set[asyncio.Queue[Candle]] = set()
        self.market_events = 0
        self.stale_events = 0
        self.closed_candle_delivery_drops = 0
        self.trade_diagnostics = TradeDiagnostics()

    @property
    def latest(self) -> dict[Symbol, MarketUpdate]:
        return dict(self._latest)

    @property
    def connected(self) -> bool:
        return bool(getattr(self._provider, "connected", False))

    @property
    def reconnect_count(self) -> int:
        return int(getattr(self._provider, "reconnect_count", 0))

    @property
    def error_count(self) -> int:
        return int(getattr(self._provider, "error_count", 0))

    @property
    def websocket_diagnostics(self) -> dict[str, object] | None:
        diagnostics = getattr(self._provider, "websocket_diagnostics", None)
        return diagnostics.snapshot() if diagnostics is not None else None

    def mark_runtime_task_created(self) -> None:
        diagnostics = getattr(self._provider, "websocket_diagnostics", None)
        if diagnostics is not None:
            diagnostics.mark_task_created()

    def mark_runtime_task_finished(self, exc: BaseException | None = None) -> None:
        diagnostics = getattr(self._provider, "websocket_diagnostics", None)
        if diagnostics is not None:
            diagnostics.mark_task_finished(exc)

    @property
    def healthy(self) -> bool:
        return self.connected and not self.candle_service.unresolved_gaps

    def readiness_reasons(
        self, *, database_required: bool, database_available: bool
    ) -> list[str]:
        reasons: list[str] = []
        if database_required and not database_available:
            reasons.append("database_unavailable")
        if not self.connected:
            reasons.append("market_stream_disconnected")
        if self.candle_service.unresolved_gaps:
            reasons.append(
                "unresolved_gaps:"
                + ",".join(
                    sorted(symbol.value for symbol in self.candle_service.unresolved_gaps)
                )
            )
        return reasons

    def trade_freshness_warnings(self) -> list[str]:
        warnings: list[str] = []
        missing = set(self._symbols) - set(self._latest)
        if missing:
            warnings.append(
                "missing_trade_data:"
                + ",".join(sorted(item.value for item in missing))
            )
        stale = [
            symbol.value
            for symbol, update in self._latest.items()
            if update.is_stale(max_age_seconds=self._max_age_seconds)
        ]
        if stale:
            warnings.append("stale_trade_data:" + ",".join(sorted(stale)))
        return warnings

    async def run(self, *, recover_startup: bool = True) -> None:
        if recover_startup:
            await self.candle_service.recover_startup(self._symbols, Timeframe.ONE_MINUTE)
        async for event in self._provider.stream(self._symbols):
            self.market_events += 1
            for queue in tuple(self._event_subscribers):
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait(event)
            if isinstance(event, Candle):
                stored = await self.candle_service.process(event)
                if stored is not None and event.is_closed and stored.is_closed:
                    for queue in tuple(self._closed_candle_subscribers):
                        if queue.full():
                            queue.get_nowait()
                            self.closed_candle_delivery_drops += 1
                        queue.put_nowait(stored)
                continue
            is_duplicate_trade_id = self.trade_diagnostics.record(event)
            if is_duplicate_trade_id:
                logger.warning(
                    "Duplicate Binance trade ID observed",
                    extra={
                        "provider": event.provider,
                        "symbol": event.symbol.value,
                        "trade_id": event.trade_id,
                    },
                )
            if event.is_stale(max_age_seconds=self._max_age_seconds):
                self.stale_events += 1
                logger.warning(
                    "Stale market update rejected",
                    extra={"provider": event.provider, "symbol": event.symbol.value},
                )
                continue
            self._latest[event.symbol] = event
            logger.info(
                "Market update",
                extra={
                    "provider": event.provider,
                    "symbol": event.symbol.value,
                    "price": str(event.price),
                    "quantity": str(event.quantity),
                    "trade_id": event.trade_id,
                    "event_time": event.event_time.isoformat(),
                },
            )
            for queue in tuple(self._subscribers):
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait(event)

    async def subscribe(self) -> AsyncIterator[MarketUpdate]:
        queue: asyncio.Queue[MarketUpdate] = asyncio.Queue(maxsize=100)
        self._subscribers.add(queue)
        try:
            while True:
                yield await queue.get()
        finally:
            self._subscribers.discard(queue)

    async def subscribe_events(self) -> AsyncIterator[MarketEvent]:
        queue: asyncio.Queue[MarketEvent] = asyncio.Queue(maxsize=256)
        self._event_subscribers.add(queue)
        try:
            while True:
                yield await queue.get()
        finally:
            self._event_subscribers.discard(queue)

    async def subscribe_closed_candles(self) -> AsyncIterator[Candle]:
        """Yield only closed candles accepted from the live provider stream.

        Startup and gap REST backfills call ``CandleService`` directly and therefore
        cannot enter this channel or masquerade as live decision opportunities.
        """
        queue: asyncio.Queue[Candle] = asyncio.Queue(maxsize=256)
        self._closed_candle_subscribers.add(queue)
        try:
            while True:
                yield await queue.get()
        finally:
            self._closed_candle_subscribers.discard(queue)
