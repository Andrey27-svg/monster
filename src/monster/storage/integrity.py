from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from monster.integrity.models import ForwardNCheckpoint, ForwardTrialEvent
from monster.storage.models import ResearchForwardNCheckpointRow, ResearchForwardTrialEventRow


class SQLAlchemyForwardIntegrityRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    @staticmethod
    def _insert(dialect: str, row_type, values: dict):
        if dialect == "postgresql":
            return postgresql_insert(row_type).values(**values)
        if dialect == "sqlite":
            return sqlite_insert(row_type).values(**values)
        raise RuntimeError("integrity storage requires PostgreSQL or SQLite")

    async def _append(self, row_type, key: str, values: dict, model, value) -> bool:
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind is not None else ""
            result = await session.execute(self._insert(dialect, row_type, values).on_conflict_do_nothing())
            if not result.rowcount:
                row = await session.get(row_type, key)
                if row is None or model.model_validate(row.payload) != value:
                    raise ValueError("immutable integrity payload conflict")
            return bool(result.rowcount)

    async def append_event(self, value: ForwardTrialEvent) -> bool:
        return await self._append(ResearchForwardTrialEventRow, value.event_id, {
            "event_id": value.event_id, "experiment_id": value.experiment_id,
            "enrollment_id": value.enrollment_id, "trade_id": value.trade_id,
            "event_type": value.event_type.value, "event_time": value.event_time,
            "recorded_at": value.recorded_at, "sequence": value.sequence,
            "source": value.source, "reason": value.reason, "fingerprint": value.fingerprint,
            "payload": value.model_dump(mode="json"),
        }, ForwardTrialEvent, value)

    async def list_events(self, experiment_id: str) -> list[ForwardTrialEvent]:
        query = select(ResearchForwardTrialEventRow).where(
            ResearchForwardTrialEventRow.experiment_id == experiment_id
        ).order_by(ResearchForwardTrialEventRow.sequence)
        async with self._sessions() as session:
            rows = list((await session.scalars(query)).all())
        return [ForwardTrialEvent.model_validate(item.payload) for item in rows]

    async def append_checkpoint(self, value: ForwardNCheckpoint) -> bool:
        return await self._append(ResearchForwardNCheckpointRow, value.checkpoint_id, {
            "checkpoint_id": value.checkpoint_id, "experiment_id": value.experiment_id,
            "authoritative_n": value.authoritative_n,
            "ledger_last_sequence": value.ledger_last_sequence,
            "ledger_fingerprint": value.ledger_fingerprint, "recorded_at": value.recorded_at,
            "reason": value.reason, "fingerprint": value.fingerprint,
            "payload": value.model_dump(mode="json"),
        }, ForwardNCheckpoint, value)

    async def list_checkpoints(self, experiment_id: str) -> list[ForwardNCheckpoint]:
        query = select(ResearchForwardNCheckpointRow).where(
            ResearchForwardNCheckpointRow.experiment_id == experiment_id
        ).order_by(ResearchForwardNCheckpointRow.recorded_at, ResearchForwardNCheckpointRow.ledger_last_sequence)
        async with self._sessions() as session:
            rows = list((await session.scalars(query)).all())
        return [ForwardNCheckpoint.model_validate(item.payload) for item in rows]
