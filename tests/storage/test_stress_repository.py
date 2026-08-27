from __future__ import annotations

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from monster.storage.database import Base
from monster.storage.stress import SQLAlchemyStressAuditRepository
from monster.stress.catalog import phase_7_5_scenarios
from monster.stress.executor import DefaultStressExecutor


async def test_stress_audit_round_trip_and_idempotency() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    repository = SQLAlchemyStressAuditRepository(
        async_sessionmaker(engine, expire_on_commit=False)
    )
    result = await DefaultStressExecutor()(phase_7_5_scenarios()[0])

    assert await repository.append(result) is True
    assert await repository.append(result) is False
    assert await repository.history() == (result,)
    await engine.dispose()
