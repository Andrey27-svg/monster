from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from monster.forward.benchmark import calendar_benchmarks
from monster.market.models import Candle, Symbol
from monster.market.repository import InMemoryCandleRepository
from tests.forward.test_service import T0, collecting_service


def candle(symbol, minute, close):
    opened = T0 + timedelta(minutes=minute)
    return Candle(
        symbol=symbol, open_time=opened, close_time=opened + timedelta(minutes=1),
        open=Decimal(close), high=Decimal(close), low=Decimal(close), close=Decimal(close),
        volume=Decimal("1"), is_closed=True, source="binance",
        event_time=opened + timedelta(minutes=1), received_at=opened + timedelta(minutes=1),
    )


@pytest.mark.asyncio
async def test_benchmarks_are_bounded_and_ignore_future_candles():
    _, _, experiment = await collecting_service()
    repository = InMemoryCandleRepository()
    for symbol in experiment.universe:
        await repository.upsert(candle(symbol, 0, "100"))
        await repository.upsert(candle(symbol, 4, "110"))
        await repository.upsert(candle(symbol, 10, "999"))
    first = await calendar_benchmarks(repository, experiment, as_of=T0 + timedelta(minutes=6))
    await repository.upsert(candle(Symbol.BTC_USDT, 11, "1"))
    second = await calendar_benchmarks(repository, experiment, as_of=T0 + timedelta(minutes=6))
    assert first == second
    assert first["BTC_BUY_HOLD"] == Decimal("0.1")
    assert first["EQUAL_WEIGHT_UNIVERSE"] == Decimal("0.1")

