"""Read-only compare of a stored Binance candle with public REST."""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timedelta

from monster.common.config import Settings
from monster.market.binance import BinanceMarketDataProvider
from monster.market.models import Symbol, Timeframe
from monster.storage.candles import SQLAlchemyCandleRepository
from monster.storage.database import create_database_engine, create_session_factory


FIELDS = ("close_time", "open", "high", "low", "close", "volume", "quote_volume", "number_of_trades", "is_closed")


async def run(symbol: Symbol, opened: datetime) -> None:
    settings = Settings()
    engine = create_database_engine(settings.database_url)
    try:
        repository = SQLAlchemyCandleRepository(create_session_factory(engine))
        provider = BinanceMarketDataProvider(settings.market_data_ws_url, settings.market_data_rest_url)
        stored = await repository.get_by_identity(symbol, Timeframe.ONE_MINUTE, opened, "binance")
        public = (await provider.fetch_candles(
            symbol, Timeframe.ONE_MINUTE, limit=1, start_time=opened,
            end_time=opened + timedelta(minutes=1),
        ))[0]
        print(json.dumps({
            name: {"stored": str(getattr(stored, name)), "public": str(getattr(public, name)), "equal": getattr(stored, name) == getattr(public, name)}
            for name in FIELDS
        }, indent=2))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("symbol", type=Symbol)
    parser.add_argument("open_time", type=datetime.fromisoformat)
    args = parser.parse_args()
    asyncio.run(run(args.symbol, args.open_time))
