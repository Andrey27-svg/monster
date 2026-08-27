from __future__ import annotations

from decimal import Decimal

from sqlalchemy.ext.asyncio import create_async_engine

from monster.decision.replay import DecisionReplayRunner
from monster.features.calculator import FeatureCalculator
from monster.replay.session import ReplaySession
from monster.replay.source import InMemoryHistoricalMarketDataSource
from monster.scanner.scoring import OpportunityScorer
from monster.scanner.service import ScannerService
from monster.storage.database import Base, create_session_factory
from monster.storage.decision import SQLAlchemyDecisionRepository
from monster.storage.paper import SQLAlchemyPaperRepository
from monster.storage.replay import SQLAlchemyReplaySessionStore
from monster.storage.risk import SQLAlchemyRiskRepository
from tests.decision.test_replay import replay_decision_policy
from tests.replay.helpers import make_replay_candles, make_replay_config
from tests.risk.helpers import liberal_policy


async def test_automatic_replay_audit_survives_sql_repository_restart() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = create_session_factory(engine)
    session_id = "00000000-0000-0000-0000-000000000071"
    config = make_replay_config(minutes=6, seed=71)
    replay = await ReplaySession.create(
        config=config,
        source=InMemoryHistoricalMarketDataSource(
            {config.symbols[0]: make_replay_candles(config)}
        ),
        calculator=FeatureCalculator(),
        scanner=ScannerService(OpportunityScorer()),
        replay_session_id=session_id,
        repository=SQLAlchemyPaperRepository(sessions, account_id=session_id),
        store=SQLAlchemyReplaySessionStore(sessions),
    )
    runner = await DecisionReplayRunner.create(
        replay,
        decision_policy=replay_decision_policy(),
        risk_policy=liberal_policy(),
        decision_repository=SQLAlchemyDecisionRepository(sessions),
        risk_repository=SQLAlchemyRiskRepository(sessions),
        requested_open_notional_rub=Decimal("100"),
    )

    result = await runner.run()
    restarted = SQLAlchemyDecisionRepository(sessions)
    records = await restarted.list_decisions(session_id)
    open_record = next(
        record for record in records if record.decision.action.value == "OPEN_LONG"
    )
    thesis = await restarted.get_thesis(
        session_id, open_record.decision.thesis_id
    )

    assert result.performance.audit_records == 6
    assert len(records) == 6
    assert open_record.execution_status == "EXECUTED"
    assert thesis is not None
    assert thesis.originating_decision_id == open_record.decision.decision_id
    await engine.dispose()
