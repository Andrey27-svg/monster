from __future__ import annotations

import asyncio

from monster.common.config import get_settings
from monster.market.binance import BinanceMarketDataProvider
from monster.market.models import Candle, Symbol
from monster.market.models import Timeframe


async def receive_all_symbols_and_klines() -> None:
    settings = get_settings()
    symbols = settings.market_symbols
    provider = BinanceMarketDataProvider(
        settings.market_data_ws_url,
        settings.market_data_rest_url,
        reconnect_initial_seconds=settings.market_data_reconnect_initial_seconds,
        reconnect_max_seconds=settings.market_data_reconnect_max_seconds,
    )
    rest_candles = await provider.fetch_candles(
        Symbol.BTC_USDT, Timeframe.ONE_MINUTE, limit=2
    )
    print(rest_candles[-1].model_dump_json())
    trades: set[Symbol] = set()
    klines: set[Symbol] = set()
    async for event in provider.stream(symbols):
        if isinstance(event, Candle):
            if event.symbol not in klines:
                print(event.model_dump_json())
            klines.add(event.symbol)
        else:
            if event.symbol not in trades:
                print(event.model_dump_json())
            trades.add(event.symbol)
        if trades == set(symbols) and klines == set(symbols):
            return


async def main() -> None:
    async with asyncio.timeout(45):
        await receive_all_symbols_and_klines()


if __name__ == "__main__":
    asyncio.run(main())
