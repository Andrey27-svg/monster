from __future__ import annotations

from decimal import Decimal

from sqlalchemy.ext.asyncio import create_async_engine

from monster.decision.adapters import decision_to_thesis
from monster.decision.policy import BaselineDecisionPolicy
from monster.storage.database import Base, create_session_factory
from monster.storage.decision import SQLAlchemyDecisionRepository
from monster.storage.models import DecisionAuditRow, DecisionThesisRow  # noqa: F401
from monster.storage.paper import SQLAlchemyPaperRepository
from tests.decision.helpers import NOW, make_context


async def test_decision_and_thesis_audit_survive_repository_restart() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = create_session_factory(engine)
    paper = SQLAlchemyPaperRepository(sessions)
    await paper.ensure_account(Decimal("1000"))
    decision = BaselineDecisionPolicy().decide(make_context())
    first = SQLAlchemyDecisionRepository(sessions)
    saved = await first.save("default", decision, decision_to_thesis(decision))
    await first.record_outcome(
        "default",
        decision.decision_id,
        risk_decision_id="risk-id",
        risk_status="REDUCED",
        approved_notional_rub=Decimal("50"),
        paper_transaction_id="paper-id",
        position_id="position-id",
        execution_status="EXECUTED",
        execution_error=None,
        updated_at=NOW,
    )

    restarted = SQLAlchemyDecisionRepository(sessions)
    loaded = await restarted.get("default", decision.decision_id)
    thesis = await restarted.get_thesis("default", decision.thesis_id)
    duplicate = await restarted.save(
        "default", decision, decision_to_thesis(decision)
    )

    assert saved.is_new is True
    assert loaded is not None
    assert loaded.decision == decision
    assert loaded.execution_status == "EXECUTED"
    assert thesis == decision_to_thesis(decision)
    assert duplicate.is_new is False
    assert len(await restarted.list_decisions("default")) == 1
    await engine.dispose()


async def test_identical_deterministic_decision_is_scoped_per_replay_account() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = create_session_factory(engine)
    first_account = SQLAlchemyPaperRepository(sessions, account_id="replay-a")
    second_account = SQLAlchemyPaperRepository(sessions, account_id="replay-b")
    await first_account.ensure_account(Decimal("1000"))
    await second_account.ensure_account(Decimal("1000"))
    decision = BaselineDecisionPolicy().decide(make_context())
    repository = SQLAlchemyDecisionRepository(sessions)

    first = await repository.save(
        "replay-a", decision, decision_to_thesis(decision)
    )
    second = await repository.save(
        "replay-b", decision, decision_to_thesis(decision)
    )

    assert first.is_new is True
    assert second.is_new is True
    assert (await repository.get("replay-a", decision.decision_id)) is not None
    assert (await repository.get("replay-b", decision.decision_id)) is not None
    await engine.dispose()
