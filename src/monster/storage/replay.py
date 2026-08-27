from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from monster.replay.models import ReplayConfig, ReplaySessionState, ReplayStatus
from monster.storage.models import ReplaySessionRow


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class SQLAlchemyReplaySessionStore:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def save(self, state: ReplaySessionState) -> None:
        async with self._sessions() as session, session.begin():
            row = await session.get(ReplaySessionRow, state.replay_session_id)
            config_json = state.config.model_dump(mode="json")
            execution_json = state.config.execution.model_dump(mode="json")
            if row is None:
                row = ReplaySessionRow(
                    replay_session_id=state.replay_session_id,
                    status=state.status.value,
                    start_time=state.config.start_time,
                    end_time=state.config.end_time,
                    current_time=state.current_time,
                    symbols=[symbol.value for symbol in state.config.symbols],
                    config=config_json,
                    config_version=state.config.config_version,
                    feature_version=state.config.feature_version,
                    scanner_version=state.config.scanner_version,
                    execution_assumptions=execution_json,
                    seed=state.config.seed,
                    dataset_fingerprint=state.dataset_fingerprint,
                    playback_speed=state.config.playback_speed,
                    steps_completed=state.steps_completed,
                    created_at=state.created_at,
                    completed_at=state.completed_at,
                )
                session.add(row)
            else:
                row.status = state.status.value
                row.current_time = state.current_time
                row.steps_completed = state.steps_completed
                row.completed_at = state.completed_at

    async def get(self, replay_session_id: str) -> ReplaySessionState | None:
        async with self._sessions() as session:
            row = await session.get(ReplaySessionRow, replay_session_id)
        if row is None:
            return None
        return ReplaySessionState(
            replay_session_id=row.replay_session_id,
            status=ReplayStatus(row.status),
            config=ReplayConfig.model_validate(row.config),
            dataset_fingerprint=row.dataset_fingerprint,
            current_time=_utc(row.current_time),
            steps_completed=row.steps_completed,
            created_at=_utc(row.created_at),
            completed_at=_utc(row.completed_at) if row.completed_at else None,
        )
