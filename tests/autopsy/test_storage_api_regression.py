from __future__ import annotations

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import create_async_engine

from monster.api.app import create_app
from monster.autopsy.models import AnalysisMode
from monster.autopsy.repository import InMemoryAutopsyRepository
from monster.autopsy.service import TradeAutopsyService
from monster.common.config import Settings
from monster.decision.models import DecisionContext
from monster.decision.policy import BaselineDecisionPolicy
from monster.risk.models import RiskEvaluationContext
from monster.storage.autopsy import SQLAlchemyAutopsyRepository
from monster.storage.database import Base, create_session_factory
from monster.storage.models import ExperienceRecordRow, TradeAutopsyRow
from tests.autopsy.helpers import input_value
from tests.decision.helpers import make_context


async def test_sql_round_trip_idempotency_and_compact_payload() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = create_session_factory(engine)
    repository = SQLAlchemyAutopsyRepository(sessions)
    service = TradeAutopsyService(repository)
    try:
        first = await service.analyze(input_value(pattern="systemic"))
        second = await service.analyze(input_value(pattern="systemic"))
        assert first[0] == second[0]
        async with sessions() as session:
            assert await session.scalar(select(func.count()).select_from(TradeAutopsyRow)) == 1
            assert await session.scalar(select(func.count()).select_from(ExperienceRecordRow)) == 1
            row = await session.get(TradeAutopsyRow, first[0].autopsy_id)
            assert row.uncompressed_bytes > len(row.payload)
    finally:
        await engine.dispose()


async def test_read_only_autopsy_api() -> None:
    repository = InMemoryAutopsyRepository()
    service = TradeAutopsyService(repository)
    autopsy = (await service.analyze(input_value(pattern="systemic")))[0]
    app = create_app(
        Settings(database_required=False, market_data_enabled=False, intelligence_enabled=False, autopsy_enabled=True),
        autopsy_repository=repository,
    )
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            detail = await client.get(f"/autopsy/trades/{autopsy.trade_id}")
            history = await client.get("/autopsy/history", params={"symbol": "SOL/USDT"})
            experience = await client.get("/autopsy/experience")
            summary = await client.get("/autopsy/experience/summary")
            timeline = await client.get(f"/autopsy/timeline/{autopsy.trade_id}")
            hypotheses = await client.get(f"/autopsy/hypotheses/{autopsy.trade_id}")
    assert detail.status_code == 200
    assert len(history.json()) == len(experience.json()) == 1
    assert summary.json()["sample_size"] == 1
    assert timeline.json()["post_exit_is_diagnostic_only"] is True
    assert hypotheses.json()["causal_probability"] is None
    assert hypotheses.json()["causal_proof"] is False


def test_autopsy_has_no_financial_dependency_edge() -> None:
    context = make_context()
    before = BaselineDecisionPolicy().decide(context)
    TradeAutopsyService(InMemoryAutopsyRepository())
    after = BaselineDecisionPolicy().decide(context)
    assert before == after
    assert "autopsy" not in DecisionContext.model_fields
    assert "autopsy" not in RiskEvaluationContext.model_fields


def test_analysis_modes_are_explicit_and_not_silent_aliases() -> None:
    assert len(set(AnalysisMode)) == 3
    assert AnalysisMode.LIVE_KNOWLEDGE.historical_mode.value == "MONSTER_KNOWN_AT_TIME"
    assert AnalysisMode.RETROSPECTIVE_RESEARCH.historical_mode.value == "HISTORICAL_RESEARCH"
    assert AnalysisMode.MARKET_ONLY.historical_mode is None
