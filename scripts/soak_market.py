from __future__ import annotations

import argparse
import asyncio
import json
from contextlib import suppress

from monster.common.config import get_settings
from monster.common.logging import configure_logging
from monster.market.binance import BinanceMarketDataProvider
from monster.market.candles import CandleService
from monster.market.models import Symbol
from monster.market.observer import MarketObserver
from monster.market.repository import InMemoryCandleRepository
from monster.storage.candles import SQLAlchemyCandleRepository
from monster.storage.database import (
    check_database,
    create_database_engine,
    create_session_factory,
)


async def run_soak(minutes: float) -> dict[str, int | float]:
    settings = get_settings()
    symbols = settings.market_symbols
    configure_logging(settings.log_level)
    engine = None
    if settings.database_required:
        engine = create_database_engine(settings.database_url)
        await check_database(engine)
        repository = SQLAlchemyCandleRepository(create_session_factory(engine))
    else:
        repository = InMemoryCandleRepository()
    provider = BinanceMarketDataProvider(
        settings.market_data_ws_url,
        settings.market_data_rest_url,
        reconnect_initial_seconds=settings.market_data_reconnect_initial_seconds,
        reconnect_max_seconds=settings.market_data_reconnect_max_seconds,
    )
    candle_service = CandleService(
        repository,
        provider,
        max_age_seconds=settings.market_data_max_age_seconds,
        future_tolerance_seconds=settings.market_data_future_tolerance_seconds,
        backfill_limit=settings.market_data_backfill_limit,
    )
    observer = MarketObserver(
        provider,
        candle_service,
        symbols,
        max_age_seconds=settings.market_data_max_age_seconds,
    )
    task = asyncio.create_task(observer.run())
    try:
        await asyncio.sleep(minutes * 60)
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        if engine is not None:
            await engine.dispose()
    return {
        "minutes": minutes,
        "events": observer.market_events,
        **observer.trade_diagnostics.snapshot(),
        "reconnect_count": provider.reconnect_count,
        "stale_events": observer.stale_events + candle_service.metrics.stale_events,
        "detected_gaps": candle_service.metrics.detected_gaps,
        "recovered_gaps": candle_service.metrics.recovered_gaps,
        "errors": provider.error_count + candle_service.metrics.errors,
        "unresolved_gaps": len(candle_service.unresolved_gaps),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run a bounded Monster market-data soak test")
    parser.add_argument("--minutes", type=float, default=30, help="Duration in minutes")
    return parser.parse_args()


if __name__ == "__main__":
    arguments = parse_args()
    if arguments.minutes <= 0:
        raise SystemExit("--minutes must be greater than zero")
    print(json.dumps(asyncio.run(run_soak(arguments.minutes)), indent=2))
