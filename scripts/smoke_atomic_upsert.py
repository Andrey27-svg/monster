from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from monster.common.config import get_settings
from monster.market.models import Candle, Symbol, Timeframe
from monster.storage.candles import SQLAlchemyCandleRepository
from monster.storage.database import create_database_engine, create_session_factory


OPEN_TIME = datetime(2026, 1, 1, tzinfo=UTC)
SOURCE = "phase6_6_atomic_smoke"


def candle(close: str, *, closed: bool = True) -> Candle:
    close_value = Decimal(close)
    return Candle(
        symbol=Symbol.BTC_USDT,
        timeframe=Timeframe.ONE_MINUTE,
        open_time=OPEN_TIME,
        close_time=OPEN_TIME + timedelta(minutes=1) - timedelta(milliseconds=1),
        open=Decimal("100"),
        high=max(Decimal("101"), close_value),
        low=Decimal("99"),
        close=close_value,
        volume=Decimal("10"),
        quote_volume=Decimal("1000"),
        number_of_trades=10,
        is_closed=closed,
        source=SOURCE,
        event_time=OPEN_TIME,
        received_at=OPEN_TIME,
    )


async def main() -> None:
    engine = create_database_engine(get_settings().database_url)
    sessions = create_session_factory(engine)
    first = SQLAlchemyCandleRepository(sessions)
    second = SQLAlchemyCandleRepository(sessions)
    try:
        results = await asyncio.gather(
            first.upsert(candle("101")),
            second.upsert(candle("103")),
        )
        await first.upsert(candle("102", closed=False))
        stored = await first.get_range(
            Symbol.BTC_USDT,
            Timeframe.ONE_MINUTE,
            start_time=OPEN_TIME,
            end_time=OPEN_TIME + timedelta(minutes=1),
            source=SOURCE,
        )
        if len(stored) != 1 or not stored[0].is_closed:
            raise RuntimeError("atomic candle invariants failed")
        print(
            json.dumps(
                {
                    "dialect": engine.dialect.name,
                    "concurrent_tasks_completed": len(results),
                    "stored_rows": len(stored),
                    "closed_candle_remained_closed": stored[0].is_closed,
                    "final_close": str(stored[0].close),
                    "source": SOURCE,
                },
                indent=2,
            )
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
