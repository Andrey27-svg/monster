from __future__ import annotations

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from monster.agents.models import EvidenceKind
from monster.agents.provider import DeterministicAgentModelProvider
from monster.agents.sandbox import AgentSandbox
from monster.storage.agents import SQLAlchemyAgentResearchRepository
from monster.storage.database import Base

from tests.agents.helpers import bundle, item


async def test_sql_roundtrip_idempotency_and_immutability():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    repository = SQLAlchemyAgentResearchRepository(async_sessionmaker(engine, expire_on_commit=False))
    provider = DeterministicAgentModelProvider()
    sandbox = AgentSandbox(provider, repository)
    value = bundle(item(EvidenceKind.MARKET, "market", stance="BULL"))
    first = await sandbox.run(value)
    second = await sandbox.run(value)
    assert first == second
    assert len(await repository.list_runs()) == 1
    assert len(await repository.list_opinions(first.run.run_id)) == 6
    assert await repository.get_conclusion(first.run.run_id) == first.conclusion
    assert len(await repository.list_audit(first.run.run_id)) >= 8
    assert len(provider.calls) == 6
    await engine.dispose()

