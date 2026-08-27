from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import create_async_engine

from monster.market.models import Symbol
from monster.market.multiexchange import calculate_cross_exchange_snapshot
from monster.market.venue import ExchangeVenue, MultiExchangeConfig, VenueHealthState, VenueObservation
from monster.storage.database import Base, create_session_factory
from monster.storage.multiexchange import SQLAlchemyCrossExchangeSnapshotRepository
from monster.storage.models import CrossExchangeObservationRow


async def test_cross_exchange_audit_is_content_addressed_and_round_trips() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    repository = SQLAlchemyCrossExchangeSnapshotRepository(create_session_factory(engine))
    as_of = datetime(2026, 8, 11, tzinfo=UTC)
    observations = {
        venue: VenueObservation(
            venue=venue,
            available=True,
            price="100" if venue is ExchangeVenue.BINANCE else "101",
            event_time=as_of,
            freshness_seconds=0,
            health=VenueHealthState.HEALTHY,
            source_identity=venue.value,
        )
        for venue in ExchangeVenue
    }
    snapshot = calculate_cross_exchange_snapshot(
        symbol=Symbol.BTC_USDT,
        as_of=as_of,
        observations=observations,
        config=MultiExchangeConfig(),
    )
    try:
        assert await repository.save(snapshot) is True
        assert await repository.save(snapshot) is False
        loaded = await repository.latest(Symbol.BTC_USDT)
        assert loaded == snapshot
    finally:
        await engine.dispose()


async def test_cross_exchange_audit_retention_is_strictly_bounded() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = create_session_factory(engine)
    repository = SQLAlchemyCrossExchangeSnapshotRepository(sessions, max_entries=2)
    try:
        for offset in range(3):
            as_of = datetime(2026, 8, 11, tzinfo=UTC) + timedelta(minutes=offset)
            observations = {
                venue: VenueObservation(
                    venue=venue,
                    available=True,
                    price=100 + offset,
                    event_time=as_of,
                    freshness_seconds=0,
                    health=VenueHealthState.HEALTHY,
                    source_identity=f"{venue.value}-{offset}",
                )
                for venue in ExchangeVenue
            }
            await repository.save(
                calculate_cross_exchange_snapshot(
                    symbol=Symbol.BTC_USDT,
                    as_of=as_of,
                    observations=observations,
                    config=MultiExchangeConfig(),
                )
            )
        async with sessions() as session:
            count = await session.scalar(
                select(func.count()).select_from(CrossExchangeObservationRow)
            )
        latest = await repository.latest(Symbol.BTC_USDT)
        assert count == 2
        assert latest is not None
        assert latest.as_of == datetime(2026, 8, 11, 0, 2, tzinfo=UTC)
    finally:
        await engine.dispose()
