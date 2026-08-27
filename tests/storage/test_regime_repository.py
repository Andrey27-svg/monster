from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import create_async_engine

from monster.market.models import Symbol
from monster.regime.engine import MarketRegimeEngine
from monster.regime.service import make_observation
from monster.regime.shock import SystemicShockGuard
from monster.storage.database import Base, create_session_factory
from monster.storage.models import RegimeShockObservationRow
from monster.storage.regime import SQLAlchemyRegimeShockRepository
from tests.regime.helpers import make_market


async def test_regime_shock_audit_is_content_addressed_and_reconstructable() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    repository = SQLAlchemyRegimeShockRepository(create_session_factory(engine))
    market = make_market()
    as_of = market[Symbol.BTC_USDT][-1].close_time
    regime = MarketRegimeEngine().calculate(market, as_of=as_of)
    shock = SystemicShockGuard().evaluate(regime)
    observation = make_observation(
        regime,
        shock,
        dataset_fingerprint="a" * 64,
        manifest_fingerprint="b" * 64,
    )
    try:
        assert await repository.save(observation) is True
        assert await repository.save(observation) is False
        assert await repository.latest() == observation
        assert await repository.history(limit=10) == [observation]
        async with create_session_factory(engine)() as session:
            count = await session.scalar(
                select(func.count()).select_from(RegimeShockObservationRow)
            )
        assert count == 1
    finally:
        await engine.dispose()
