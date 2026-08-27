from datetime import UTC, datetime, timedelta
import asyncio

from sqlalchemy.ext.asyncio import create_async_engine

from monster.market.models import Symbol, Timeframe
from monster.storage.candles import SQLAlchemyCandleRepository
from monster.storage.database import Base, create_session_factory
from monster.storage.models import OHLCVCandle  # noqa: F401
from tests.helpers import make_candle


async def make_repository() -> tuple[SQLAlchemyCandleRepository, object]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return SQLAlchemyCandleRepository(create_session_factory(engine)), engine


async def test_sql_repository_upserts_duplicate_identity() -> None:
    repository, engine = await make_repository()
    opened = datetime(2026, 8, 9, 12, 0, tzinfo=UTC)
    try:
        await repository.upsert(make_candle(open_time=opened, close="101", is_closed=False))
        await repository.upsert(make_candle(open_time=opened, close="103", is_closed=True))

        candles = await repository.get_latest(
            Symbol.BTC_USDT, Timeframe.ONE_MINUTE, limit=10
        )
        assert len(candles) == 1
        assert candles[0].close == 103
        assert candles[0].is_closed is True
        assert candles[0].created_at is not None
        assert candles[0].updated_at is not None
    finally:
        await engine.dispose()


async def test_concurrent_overlapping_candle_upsert_is_atomic() -> None:
    repository, engine = await make_repository()
    opened = datetime(2026, 8, 9, 12, 0, tzinfo=UTC)
    try:
        await asyncio.gather(
            repository.upsert(make_candle(open_time=opened, close="101")),
            repository.upsert(make_candle(open_time=opened, close="103")),
        )
        candles = await repository.get_latest(
            Symbol.BTC_USDT, Timeframe.ONE_MINUTE, limit=10
        )
        assert len(candles) == 1
        assert candles[0].close in {101, 103}
        assert candles[0].is_closed is True
    finally:
        await engine.dispose()


async def test_sql_repository_latest_range_and_last_closed_queries() -> None:
    repository, engine = await make_repository()
    opened = datetime(2026, 8, 9, 12, 0, tzinfo=UTC)
    try:
        for offset in range(4):
            await repository.upsert(
                make_candle(
                    open_time=opened + timedelta(minutes=offset),
                    is_closed=offset < 3,
                )
            )

        latest = await repository.get_latest(
            Symbol.BTC_USDT, Timeframe.ONE_MINUTE, limit=2
        )
        ranged = await repository.get_range(
            Symbol.BTC_USDT,
            Timeframe.ONE_MINUTE,
            start_time=opened + timedelta(minutes=1),
            end_time=opened + timedelta(minutes=3),
        )
        last_closed = await repository.get_last_closed(
            Symbol.BTC_USDT, Timeframe.ONE_MINUTE
        )

        assert [item.open_time for item in latest] == [
            opened + timedelta(minutes=2),
            opened + timedelta(minutes=3),
        ]
        assert [item.open_time for item in ranged] == [
            opened + timedelta(minutes=1),
            opened + timedelta(minutes=2),
        ]
        assert last_closed is not None
        assert last_closed.open_time == opened + timedelta(minutes=2)
    finally:
        await engine.dispose()


async def test_multi_range_uses_time_then_requested_symbol_order() -> None:
    repository, engine = await make_repository()
    opened = datetime(2026, 8, 9, 12, 0, tzinfo=UTC)
    symbols = (Symbol.ETH_USDT, Symbol.BTC_USDT)
    try:
        for offset in reversed(range(2)):
            for symbol in reversed(symbols):
                await repository.upsert(
                    make_candle(
                        symbol,
                        open_time=opened + timedelta(minutes=offset),
                    )
                )
        rows = await repository.get_multi_range(
            symbols,
            Timeframe.ONE_MINUTE,
            start_time=opened,
            end_time=opened + timedelta(minutes=2),
        )

        assert [(row.open_time, row.symbol) for row in rows] == [
            (opened, Symbol.ETH_USDT),
            (opened, Symbol.BTC_USDT),
            (opened + timedelta(minutes=1), Symbol.ETH_USDT),
            (opened + timedelta(minutes=1), Symbol.BTC_USDT),
        ]
    finally:
        await engine.dispose()


async def test_latest_source_filter_prevents_cross_venue_contamination() -> None:
    repository, engine = await make_repository()
    opened = datetime(2026, 8, 9, 12, 0, tzinfo=UTC)
    try:
        await repository.upsert(make_candle(open_time=opened, close="100"))
        await repository.upsert(
            make_candle(open_time=opened, close="102").model_copy(
                update={"source": "bybit_rest_history"}
            )
        )
        binance = await repository.get_latest(
            Symbol.BTC_USDT,
            Timeframe.ONE_MINUTE,
            limit=10,
            source="binance",
        )
        bybit = await repository.get_last_closed(
            Symbol.BTC_USDT,
            Timeframe.ONE_MINUTE,
            source="bybit_rest_history",
        )
        assert [item.close for item in binance] == [100]
        assert bybit is not None and bybit.close == 102
    finally:
        await engine.dispose()
