from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from monster.runtime.models import CoverageStatus, ProvenanceRange, RuntimeState, SourceCursor
from monster.storage.models import (
    MarketProvenanceRangeRow,
    RuntimeRecoveryEventRow,
    RuntimeSessionRow,
    RuntimeSourceCursorRow,
    RuntimeTransitionEventRow,
)


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _session(row: RuntimeSessionRow) -> dict[str, Any]:
    return {
        name: getattr(row, name)
        for name in (
            "session_id", "started_at", "last_heartbeat", "ended_at", "clean_shutdown",
            "shutdown_type", "startup_mode", "runtime_state", "reconciliation_status",
            "catchup_status", "market_gap_summary", "backfill_summary", "version",
            "config_fingerprint", "schema_revision",
        )
    }


class SQLAlchemyRuntimeRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def latest_session(self) -> dict[str, Any] | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(RuntimeSessionRow).order_by(RuntimeSessionRow.started_at.desc()).limit(1)
            )
        return _session(row) if row is not None else None

    async def latest_live_session(self) -> dict[str, Any] | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(RuntimeSessionRow)
                .join(
                    RuntimeTransitionEventRow,
                    RuntimeTransitionEventRow.session_id == RuntimeSessionRow.session_id,
                )
                .where(RuntimeTransitionEventRow.state == RuntimeState.LIVE.value)
                .order_by(RuntimeSessionRow.started_at.desc())
                .limit(1)
            )
        return _session(row) if row is not None else None

    async def create_session(self, values: dict[str, Any]) -> None:
        async with self._sessions() as session, session.begin():
            session.add(RuntimeSessionRow(**values))

    async def update_session(self, session_id: str, values: dict[str, Any]) -> None:
        async with self._sessions() as session, session.begin():
            row = await session.scalar(
                select(RuntimeSessionRow)
                .where(RuntimeSessionRow.session_id == session_id)
                .with_for_update()
            )
            if row is None:
                raise ValueError("runtime session not found")
            if row.ended_at is not None:
                raise ValueError("closed runtime session is immutable")
            for name, value in values.items():
                setattr(row, name, value)

    async def append_transition(
        self, session_id: str, state: RuntimeState, *, occurred_at: datetime, detail: dict[str, Any]
    ) -> None:
        async with self._sessions() as session, session.begin():
            session.add(RuntimeTransitionEventRow(
                session_id=session_id, state=state.value, occurred_at=occurred_at, detail=detail
            ))

    async def append_recovery_event(self, values: dict[str, Any]) -> bool:
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind is not None else ""
            if dialect in {"postgresql", "sqlite"}:
                statement = (
                    postgresql_insert(RuntimeRecoveryEventRow)
                    if dialect == "postgresql"
                    else sqlite_insert(RuntimeRecoveryEventRow)
                ).values(**values).on_conflict_do_nothing(index_elements=["event_key"])
                result = await session.execute(statement)
                return bool(result.rowcount)
            if await session.get(RuntimeRecoveryEventRow, values["event_key"]) is not None:
                return False
            session.add(RuntimeRecoveryEventRow(**values))
            return True

    async def list_recovery_events(self, session_id: str | None = None) -> list[dict[str, Any]]:
        query = select(RuntimeRecoveryEventRow)
        if session_id is not None:
            query = query.where(RuntimeRecoveryEventRow.session_id == session_id)
        query = query.order_by(RuntimeRecoveryEventRow.created_at)
        async with self._sessions() as session:
            rows = (await session.scalars(query)).all()
        return [
            {
                "event_key": row.event_key,
                "session_id": row.session_id,
                "event_type": row.event_type,
                "status": row.status,
                "risk_decision_id": row.risk_decision_id,
                "command_id": row.command_id,
                "detail": row.detail,
                "created_at": _utc(row.created_at),
            }
            for row in rows
        ]

    async def upsert_cursor(self, cursor: SourceCursor) -> None:
        values = cursor.model_dump(mode="python")
        values["coverage_status"] = cursor.coverage_status.value
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind is not None else ""
            statement = (
                postgresql_insert(RuntimeSourceCursorRow)
                if dialect == "postgresql"
                else sqlite_insert(RuntimeSourceCursorRow)
            ).values(**values)
            excluded = statement.excluded
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=["venue", "symbol", "timeframe", "source"],
                    set_={
                        name: getattr(excluded, name)
                        for name in values
                        if name not in {"venue", "symbol", "timeframe", "source"}
                    },
                )
            )

    async def get_cursor(
        self, venue: str, symbol: str, timeframe: str, source: str
    ) -> SourceCursor | None:
        async with self._sessions() as session:
            row = await session.scalar(select(RuntimeSourceCursorRow).where(
                RuntimeSourceCursorRow.venue == venue,
                RuntimeSourceCursorRow.symbol == symbol,
                RuntimeSourceCursorRow.timeframe == timeframe,
                RuntimeSourceCursorRow.source == source,
            ))
        if row is None:
            return None
        return SourceCursor(
            venue=row.venue, symbol=row.symbol, timeframe=row.timeframe, source=row.source,
            last_seen_event=_utc(row.last_seen_event),
            last_successful_poll=_utc(row.last_successful_poll),
            last_live_observation=_utc(row.last_live_observation),
            backfill_cursor=_utc(row.backfill_cursor), coverage_start=_utc(row.coverage_start),
            coverage_end=_utc(row.coverage_end), coverage_status=CoverageStatus(row.coverage_status),
        )

    async def append_provenance(self, value: ProvenanceRange) -> bool:
        values = value.model_dump(mode="python")
        values["ingestion_mode"] = value.ingestion_mode.value
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind is not None else ""
            statement = (
                postgresql_insert(MarketProvenanceRangeRow)
                if dialect == "postgresql"
                else sqlite_insert(MarketProvenanceRangeRow)
            ).values(**values).on_conflict_do_nothing(index_elements=["source_fingerprint"])
            result = await session.execute(statement)
            return bool(result.rowcount)
