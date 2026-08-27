from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from monster.forward.models import ForwardExperiment
from monster.market.models import Symbol, Timeframe
from monster.market.repository import CandleRepository


async def calendar_benchmarks(
    repository: CandleRepository,
    experiment: ForwardExperiment,
    *,
    as_of: datetime,
    source: str | None = "binance",
) -> dict[str, Decimal | None]:
    """Bounded close-to-close proxies for the frozen calendar interval."""
    start = experiment.sealed_at or experiment.created_at
    returns: dict[Symbol, Decimal | None] = {}
    for symbol in experiment.universe:
        entries = await repository.get_range(
            symbol, Timeframe.ONE_MINUTE,
            start_time=start - timedelta(minutes=1),
            end_time=start + timedelta(minutes=2), source=source,
        )
        exits = await repository.get_range(
            symbol, Timeframe.ONE_MINUTE,
            start_time=as_of - timedelta(minutes=2),
            end_time=as_of + timedelta(microseconds=1), source=source,
        )
        entry = next((item for item in entries if item.is_closed and item.close_time >= start), None)
        exit_candle = next(
            (item for item in reversed(exits) if item.is_closed and item.close_time <= as_of),
            None,
        )
        returns[symbol] = (
            exit_candle.close / entry.close - Decimal("1")
            if entry is not None and exit_candle is not None and exit_candle.close_time >= entry.close_time
            else None
        )
    available = [value for value in returns.values() if value is not None]
    return {
        "CASH": Decimal("0"),
        "BTC_BUY_HOLD": returns.get(Symbol.BTC_USDT),
        "EQUAL_WEIGHT_UNIVERSE": (
            sum(available, Decimal("0")) / len(available) if available else None
        ),
    }
