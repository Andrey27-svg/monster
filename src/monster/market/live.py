from __future__ import annotations

import asyncio
import logging
from contextlib import suppress

from monster.market.binance_venue import BinanceVenueMarketDataProvider, binance_venue_event
from monster.market.bybit import BybitMarketDataProvider
from monster.market.models import Symbol
from monster.market.multiexchange import MultiExchangeMarketIntelligence
from monster.market.observer import MarketObserver
from monster.market.venue import ExchangeVenue


logger = logging.getLogger(__name__)


class MultiExchangeLiveCoordinator:
    """Bounded shadow sidecar. Failures never stop the Binance analytical path."""

    def __init__(
        self,
        observer: MarketObserver,
        binance: BinanceVenueMarketDataProvider,
        bybit: BybitMarketDataProvider,
        intelligence: MultiExchangeMarketIntelligence,
        symbols: tuple[Symbol, ...],
        *,
        orderbook_depth: int,
        binance_orderbook_interval_seconds: float,
        snapshot_interval_seconds: float,
    ) -> None:
        self.observer = observer
        self.binance = binance
        self.bybit = bybit
        self.intelligence = intelligence
        self.symbols = symbols
        self.orderbook_depth = orderbook_depth
        self.binance_orderbook_interval_seconds = binance_orderbook_interval_seconds
        self.snapshot_interval_seconds = snapshot_interval_seconds
        self.errors = 0
        self._stop = asyncio.Event()
        self.tasks: dict[str, asyncio.Task[None]] = {}

    async def run(self) -> None:
        self.bybit.websocket_diagnostics.mark_task_created()
        pumps = (
            asyncio.create_task(self._pump_binance(), name="multi-exchange-binance"),
            asyncio.create_task(self._pump_bybit(), name="multi-exchange-bybit"),
        )
        periodic = (
            asyncio.create_task(self._poll_binance_books(), name="multi-exchange-depth"),
            asyncio.create_task(self._take_snapshots(), name="multi-exchange-snapshots"),
        )
        tasks = (*pumps, *periodic)
        self.tasks = {task.get_name(): task for task in tasks}
        for task in tasks:
            task.add_done_callback(self._surface_task_result)
        try:
            await self._stop.wait()
            for task in pumps:
                task.cancel()
            for task in pumps:
                with suppress(asyncio.CancelledError):
                    await task
            await asyncio.gather(*periodic)
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with suppress(asyncio.CancelledError):
                    await task

    def task_status(self) -> dict[str, dict[str, object]]:
        return {
            name: {
                "created": True,
                "running": not task.done(),
                "cancelled": task.cancelled(),
                "done": task.done(),
            }
            for name, task in self.tasks.items()
        }

    def _surface_task_result(self, task: asyncio.Task[None]) -> None:
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            self.errors += 1
            if task.get_name() == "multi-exchange-bybit":
                self.bybit.websocket_diagnostics.mark_task_finished(exc)
            logger.error(
                "Multi-exchange background task failed",
                extra={"task_name": task.get_name(), "exception_type": type(exc).__name__},
                exc_info=(type(exc), exc, exc.__traceback__),
            )

    def stop(self) -> None:
        self._stop.set()

    async def _pump_binance(self) -> None:
        async for event in self.observer.subscribe_events():
            self.intelligence.set_connected(
                ExchangeVenue.BINANCE, self.observer.connected
            )
            self.intelligence.ingest(binance_venue_event(event))

    async def _pump_bybit(self) -> None:
        async for event in self.bybit.stream(self.symbols):
            self.intelligence.set_connected(ExchangeVenue.BYBIT, self.bybit.connected)
            self.intelligence.ingest(event)

    async def _poll_binance_books(self) -> None:
        while not self._stop.is_set():
            for symbol in self.symbols:
                if self._stop.is_set():
                    break
                try:
                    book = await self.binance.get_orderbook_snapshot(
                        symbol, depth=self.orderbook_depth
                    )
                    self.intelligence.ingest(book)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    self.errors += 1
                    logger.warning(
                        "Binance shadow orderbook refresh failed",
                        extra={"symbol": symbol.value},
                        exc_info=True,
                    )
            await self._sleep_or_stop(self.binance_orderbook_interval_seconds)

    async def _take_snapshots(self) -> None:
        while not self._stop.is_set():
            self.intelligence.set_connected(
                ExchangeVenue.BINANCE, self.observer.connected
            )
            self.intelligence.set_connected(ExchangeVenue.BYBIT, self.bybit.connected)
            self.intelligence.set_provider_counters(
                ExchangeVenue.BINANCE,
                reconnects=self.observer.reconnect_count,
                rest_errors=self.errors,
                rate_limits=0,
            )
            self.intelligence.set_provider_counters(
                ExchangeVenue.BYBIT,
                reconnects=self.bybit.reconnect_count,
                rest_errors=self.bybit.error_count,
                rate_limits=self.bybit.rate_limit_count,
            )
            for symbol in self.symbols:
                if self._stop.is_set():
                    break
                try:
                    await self.intelligence.snapshot(symbol)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    self.errors += 1
                    logger.warning(
                        "Cross-exchange shadow snapshot failed",
                        extra={"symbol": symbol.value},
                        exc_info=True,
                    )
            await self._sleep_or_stop(self.snapshot_interval_seconds)

    async def _sleep_or_stop(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=seconds)
        except TimeoutError:
            pass
