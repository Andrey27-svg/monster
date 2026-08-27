from __future__ import annotations

from sqlalchemy.ext.asyncio import create_async_engine

from monster.features.calculator import FeatureCalculator
from monster.market.models import Symbol
from monster.paper.models import OpenPaperOrder
from monster.replay.session import ReplaySession
from monster.replay.source import InMemoryHistoricalMarketDataSource
from monster.scanner.scoring import OpportunityScorer
from monster.scanner.service import ScannerService
from monster.storage.database import Base, create_session_factory
from monster.storage.paper import SQLAlchemyPaperRepository
from monster.storage.replay import SQLAlchemyReplaySessionStore
from tests.replay.helpers import make_replay_candles, make_replay_config


async def test_sql_replay_accounts_and_command_ids_are_session_scoped() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = create_session_factory(engine)
    config = make_replay_config(minutes=1)
    source = InMemoryHistoricalMarketDataSource(
        {Symbol.BTC_USDT: make_replay_candles(config)}
    )

    async def create(session_id: str) -> ReplaySession:
        return await ReplaySession.create(
            config=config,
            source=source,
            calculator=FeatureCalculator(),
            scanner=ScannerService(OpportunityScorer()),
            replay_session_id=session_id,
            repository=SQLAlchemyPaperRepository(sessions, account_id=session_id),
            store=SQLAlchemyReplaySessionStore(sessions),
        )

    try:
        first = await create("00000000-0000-0000-0000-000000000011")
        second = await create("00000000-0000-0000-0000-000000000012")
        first_fill = await first.open_long(
            OpenPaperOrder(command_id="same-manual-command", symbol=Symbol.BTC_USDT, notional_rub=10)
        )
        second_fill = await second.open_long(
            OpenPaperOrder(command_id="same-manual-command", symbol=Symbol.BTC_USDT, notional_rub=10)
        )

        assert first_fill.command_id != second_fill.command_id
        assert first_fill.account_id != second_fill.account_id
        assert len(await first.repository.list_fills()) == 1
        assert len(await second.repository.list_fills()) == 1
    finally:
        await engine.dispose()
