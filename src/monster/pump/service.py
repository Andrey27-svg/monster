"""Point-in-time candle loading shared by current Pump assessment paths."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime

from monster.market.models import Candle, Symbol, Timeframe
from monster.market.repository import CandleRepository


PUMP_REQUIRED_CANDLES = 61
PUMP_CANDLE_SOURCE = "binance"


async def load_current_pump_histories(
    repository: CandleRepository,
    symbols: Sequence[Symbol],
    *,
    as_of: datetime,
) -> dict[Symbol, tuple[Candle, ...]]:
    """Load exactly the latest eligible closed candles known at ``as_of``.

    An open live candle must not consume one of the 61 required slots. Both
    close time and observation/update time are bounded to preserve no-lookahead.
    """

    point = as_of.astimezone(UTC)
    rows = await asyncio.gather(*(
        repository.get_latest_closed_at(
            symbol,
            Timeframe.ONE_MINUTE,
            as_of=point,
            limit=PUMP_REQUIRED_CANDLES,
            source=PUMP_CANDLE_SOURCE,
        )
        for symbol in symbols
    ))
    return {
        symbol: tuple(values)
        for symbol, values in zip(symbols, rows, strict=True)
    }
