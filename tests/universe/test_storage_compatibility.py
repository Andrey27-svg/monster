from __future__ import annotations

from sqlalchemy.ext.asyncio import create_async_engine

from monster.runtime.compatibility import SchemaCompatibilityPolicy
from monster.storage.database import Base, create_session_factory
from monster.storage.universe import SQLAlchemyUniverseRepository
from tests.runtime.test_schema_compatibility import evidence
from tests.universe.test_service import T0, instrument, lifecycle
from monster.universe.models import LifecycleStatus


async def test_sql_storage_is_idempotent_and_reconstructable(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'universe.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    repo = SQLAlchemyUniverseRepository(create_session_factory(engine))
    _, iid = await instrument(repo)
    event, first = await lifecycle(repo, iid, LifecycleStatus.TRADING, T0)
    assert first is True
    assert await repo.append_lifecycle(event) is False
    assert (await repo.list_lifecycle((iid,)))[0] == event
    await engine.dispose()


def test_0020_to_0021_is_approved_research_only_additive():
    decision = SchemaCompatibilityPolicy().evaluate(
        "20260812_0020", "20260817_0021", evidence()
    )
    assert decision.compatible is True
    assert decision.transition is not None
    assert decision.transition.affected_domains[0].value == "RESEARCH_UNIVERSE_ONLY"
    assert all(name.startswith("universe_") for name in decision.transition.added_relations)


def test_0021_to_0022_is_approved_research_evidence_only_additive():
    decision = SchemaCompatibilityPolicy().evaluate(
        "20260817_0021", "20260818_0022", evidence()
    )
    assert decision.compatible is True
    assert decision.transition is not None
    assert decision.transition.affected_domains[0].value == "CONTINUOUS_RESEARCH_EVIDENCE_ONLY"
    assert all(name.startswith("research_") for name in decision.transition.added_relations)


def test_unknown_post_0022_schema_transition_remains_fail_closed():
    decision = SchemaCompatibilityPolicy().evaluate(
        "20260818_0023", "20260819_0024", evidence()
    )
    assert decision.compatible is False
    assert decision.reason == "schema_revision_mismatch"


def test_running_0021_session_can_reconcile_directly_to_0023_head():
    decision = SchemaCompatibilityPolicy().evaluate(
        "20260817_0021", "20260818_0023", evidence()
    )
    assert decision.compatible is True
    assert decision.transition is not None
    assert decision.transition.financial_runtime_compatible is True
