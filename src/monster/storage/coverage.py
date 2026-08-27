from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from monster.observability.coverage_models import (
    ProvenanceEvidence,
    RuntimeSessionEvidence,
    RuntimeTransitionEvidence,
)
from monster.storage.models import (
    MarketProvenanceRangeRow,
    RuntimeSessionRow,
    RuntimeTransitionEventRow,
)


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class SQLAlchemyCoverageEvidenceRepository:
    """Read-only column projection over existing durable telemetry."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def list_sessions(self, *, start_at, end_at):
        evidence_end = func.coalesce(
            RuntimeSessionRow.ended_at, RuntimeSessionRow.last_heartbeat
        )
        statement = (
            select(
                RuntimeSessionRow.session_id,
                RuntimeSessionRow.started_at,
                RuntimeSessionRow.last_heartbeat,
                RuntimeSessionRow.ended_at,
                RuntimeSessionRow.clean_shutdown,
                RuntimeSessionRow.startup_mode,
            )
            .where(RuntimeSessionRow.started_at < end_at, evidence_end > start_at)
            .order_by(RuntimeSessionRow.started_at, RuntimeSessionRow.session_id)
        )
        async with self._sessions() as session:
            rows = (await session.execute(statement)).all()
        return tuple(
            RuntimeSessionEvidence(
                session_id=row[0], started_at=_utc(row[1]),
                last_heartbeat=_utc(row[2]), ended_at=_utc(row[3]),
                clean_shutdown=row[4], startup_mode=row[5],
            )
            for row in rows
        )

    async def list_transitions(self, session_ids):
        if not session_ids:
            return ()
        statement = (
            select(
                RuntimeTransitionEventRow.session_id,
                RuntimeTransitionEventRow.state,
                RuntimeTransitionEventRow.occurred_at,
            )
            .where(RuntimeTransitionEventRow.session_id.in_(session_ids))
            .order_by(
                RuntimeTransitionEventRow.occurred_at,
                RuntimeTransitionEventRow.id,
            )
        )
        async with self._sessions() as session:
            rows = (await session.execute(statement)).all()
        return tuple(
            RuntimeTransitionEvidence(
                session_id=row[0], state=row[1], occurred_at=_utc(row[2])
            )
            for row in rows
        )

    async def list_provenance(self, *, start_at, end_at):
        statement = (
            select(
                MarketProvenanceRangeRow.ingestion_mode,
                MarketProvenanceRangeRow.event_start,
                MarketProvenanceRangeRow.event_end,
                MarketProvenanceRangeRow.event_count,
            )
            .where(
                MarketProvenanceRangeRow.event_start < end_at,
                MarketProvenanceRangeRow.event_end > start_at,
            )
            .order_by(MarketProvenanceRangeRow.event_start)
        )
        async with self._sessions() as session:
            rows = (await session.execute(statement)).all()
        return tuple(
            ProvenanceEvidence(
                ingestion_mode=row[0], event_start=_utc(row[1]),
                event_end=_utc(row[2]), event_count=row[3],
            )
            for row in rows
        )
