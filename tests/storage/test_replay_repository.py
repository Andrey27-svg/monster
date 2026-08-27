from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import create_async_engine

from monster.market.models import Symbol
from monster.replay.models import ReplayConfig, ReplaySessionState, ReplayStatus
from monster.storage.database import Base, create_session_factory
from monster.storage.models import ReplaySessionRow  # noqa: F401
from monster.storage.replay import SQLAlchemyReplaySessionStore


async def test_replay_session_metadata_survives_store_restart() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = create_session_factory(engine)
    first_store = SQLAlchemyReplaySessionStore(sessions)
    config = ReplayConfig(
        start_time=datetime(2026, 6, 1, tzinfo=UTC),
        end_time=datetime(2026, 6, 1, 1, tzinfo=UTC),
        symbols=(Symbol.BTC_USDT, Symbol.ETH_USDT),
        seed=1234567890123,
    )
    state = ReplaySessionState(
        replay_session_id="00000000-0000-0000-0000-000000000123",
        status=ReplayStatus.RUNNING,
        config=config,
        dataset_fingerprint="a" * 64,
        current_time=config.start_time + timedelta(minutes=10),
        steps_completed=10,
        created_at=datetime(2026, 8, 10, tzinfo=UTC),
    )
    try:
        await first_store.save(state)
        loaded = await SQLAlchemyReplaySessionStore(sessions).get(state.replay_session_id)

        assert loaded == state
        assert loaded is not None
        assert loaded.config.execution.model.value == "HISTORICAL_APPROX_EXECUTION"
    finally:
        await engine.dispose()
