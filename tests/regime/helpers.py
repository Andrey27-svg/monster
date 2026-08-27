from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from collections.abc import Callable

from monster.market.models import Candle, Symbol, Timeframe


START = datetime(2026, 7, 1, tzinfo=UTC)


def make_market(
    *,
    count: int = 181,
    return_fn: Callable[[Symbol, int], float] | None = None,
    source: str = "binance_rest_history",
) -> dict[Symbol, list[Candle]]:
    change = return_fn or (
        lambda symbol, index: 0.0005
        + (0.00005 if index % 3 == 0 else -0.000025)
        + list(Symbol).index(symbol) * 1e-7
    )
    result: dict[Symbol, list[Candle]] = {}
    for symbol in Symbol:
        price = Decimal("100")
        candles = []
        for index in range(count):
            opened = START + timedelta(minutes=index)
            opened_price = price
            price = price * (Decimal("1") + Decimal(str(change(symbol, index))))
            high = max(opened_price, price) * Decimal("1.001")
            low = min(opened_price, price) * Decimal("0.999")
            close_time = opened + timedelta(minutes=1) - timedelta(milliseconds=1)
            candles.append(
                Candle(
                    symbol=symbol,
                    timeframe=Timeframe.ONE_MINUTE,
                    open_time=opened,
                    close_time=close_time,
                    open=opened_price,
                    high=high,
                    low=low,
                    close=price,
                    volume=Decimal(1000 + index),
                    quote_volume=price * Decimal(1000 + index),
                    number_of_trades=100 + index,
                    is_closed=True,
                    source=source,
                    event_time=close_time,
                    received_at=close_time,
                )
            )
        result[symbol] = candles
    return result


def synchronized_crash(symbol: Symbol, index: int) -> float:
    if index >= 176:
        return -0.025
    return (0.0003 if index % 2 == 0 else -0.0002)


def one_alt_crash(symbol: Symbol, index: int) -> float:
    if symbol is Symbol.ADA_USDT and index >= 176:
        return -0.05
    return (0.00015 if index % 2 == 0 else -0.0001)


def volatility_spike(symbol: Symbol, index: int) -> float:
    if index >= 166:
        return 0.035 if (index + list(Symbol).index(symbol)) % 2 == 0 else -0.035
    return 0.0002 if index % 2 == 0 else -0.0002
