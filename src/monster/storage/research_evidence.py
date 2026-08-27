from __future__ import annotations

import json
import zlib

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from monster.market_context.models import AggregatedCandle, ContextTimeframe
from monster.common.fingerprint import canonical_value
from monster.research_evidence.models import (
    CollectorEvent, MarketResearchSnapshot, ResearchEvidenceSnapshot,
)
from monster.storage.models import (
    ResearchCollectorEventRow, ResearchMarketSnapshotRow,
    ResearchSymbolSnapshotRow, ResearchTimeframeCandleRow,
)


class SQLAlchemyResearchEvidenceRepository:
    def __init__(self, sessions) -> None:
        self._sessions = sessions

    @staticmethod
    def _insert(dialect, row, values):
        if dialect == "postgresql": return pg_insert(row).values(**values)
        if dialect == "sqlite": return sqlite_insert(row).values(**values)
        raise RuntimeError("research evidence requires PostgreSQL or SQLite")

    async def _save(self, row, key, values, value, model):
        raw = json.dumps(canonical_value(value), ensure_ascii=True, sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
        values.update(compression="zlib-6", payload=zlib.compress(raw, 6),
                      uncompressed_bytes=len(raw))
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind else ""
            result = await session.execute(self._insert(dialect, row, values).on_conflict_do_nothing())
            if not result.rowcount:
                existing = await session.get(row, key)
                if existing is None or getattr(existing, "fingerprint", None) != getattr(value, "fingerprint", None):
                    raise ValueError("immutable research evidence conflict")
            return bool(result.rowcount)

    async def save_market_snapshot(self, value):
        return await self._save(ResearchMarketSnapshotRow, value.snapshot_id, {
            "snapshot_id": value.snapshot_id, "as_of": value.as_of,
            "recorded_at": value.recorded_at, "state": value.state.value,
            "builder_version": value.builder_version, "fingerprint": value.fingerprint,
        }, value, MarketResearchSnapshot)

    async def save_symbol_snapshot(self, value):
        return await self._save(ResearchSymbolSnapshotRow, value.snapshot_id, {
            "snapshot_id": value.snapshot_id, "market_snapshot_id": value.market_snapshot_id,
            "symbol": value.symbol.value, "as_of": value.as_of,
            "recorded_at": value.recorded_at, "state": value.state.value,
            "knowledge_mode": value.knowledge_mode.value,
            "coverage_flags": value.coverage_flags,
            "quality_flags": list(value.quality_flags),
            "provenance_breakdown": value.provenance_breakdown,
            "builder_version": value.builder_version, "fingerprint": value.fingerprint,
        }, value, ResearchEvidenceSnapshot)

    async def save_aggregate(self, value):
        return await self._save(ResearchTimeframeCandleRow, value.fingerprint, {
            "fingerprint": value.fingerprint, "symbol": value.symbol.value,
            "timeframe": value.timeframe.value, "open_time": value.open_time,
            "close_time": value.close_time, "status": value.status.value,
            "provenance": value.provenance.value,
        }, value, AggregatedCandle)

    async def append_event(self, value):
        return await self._save(ResearchCollectorEventRow, value.event_id, {
            "event_id": value.event_id, "session_id": value.session_id,
            "event_type": value.event_type, "occurred_at": value.occurred_at,
            "fingerprint": value.fingerprint,
        }, value, CollectorEvent)

    async def list_snapshots(self, *, start=None, end=None):
        query = select(ResearchSymbolSnapshotRow)
        if start is not None: query = query.where(ResearchSymbolSnapshotRow.as_of >= start)
        if end is not None: query = query.where(ResearchSymbolSnapshotRow.as_of <= end)
        query = query.order_by(ResearchSymbolSnapshotRow.as_of, ResearchSymbolSnapshotRow.symbol)
        async with self._sessions() as session:
            rows = (await session.scalars(query)).all()
        return tuple(self._decode(row, ResearchEvidenceSnapshot) for row in rows)

    async def list_events(self, *, start=None, end=None):
        query = select(ResearchCollectorEventRow)
        if start is not None: query = query.where(ResearchCollectorEventRow.occurred_at >= start)
        if end is not None: query = query.where(ResearchCollectorEventRow.occurred_at <= end)
        query = query.order_by(ResearchCollectorEventRow.occurred_at, ResearchCollectorEventRow.event_id)
        async with self._sessions() as session:
            rows = (await session.scalars(query)).all()
        return tuple(self._decode(row, CollectorEvent) for row in rows)

    async def coverage_records(self, *, start=None, end=None):
        query = select(
            ResearchSymbolSnapshotRow.symbol, ResearchSymbolSnapshotRow.as_of,
            ResearchSymbolSnapshotRow.state, ResearchSymbolSnapshotRow.knowledge_mode,
            ResearchSymbolSnapshotRow.coverage_flags, ResearchSymbolSnapshotRow.quality_flags,
            ResearchSymbolSnapshotRow.provenance_breakdown,
        )
        if start is not None: query = query.where(ResearchSymbolSnapshotRow.as_of >= start)
        if end is not None: query = query.where(ResearchSymbolSnapshotRow.as_of <= end)
        query = query.order_by(ResearchSymbolSnapshotRow.as_of, ResearchSymbolSnapshotRow.symbol)
        async with self._sessions() as session:
            rows = (await session.execute(query)).all()
        return tuple({"symbol": row.symbol, "as_of": row.as_of, "state": row.state,
            "knowledge_mode": row.knowledge_mode, "coverage_flags": row.coverage_flags,
            "quality_flags": tuple(row.quality_flags),
            "provenance_breakdown": row.provenance_breakdown} for row in rows)

    async def latest_aggregates(self, *, symbol, timeframe: ContextTimeframe, limit=60):
        query = (select(ResearchTimeframeCandleRow)
                 .where(ResearchTimeframeCandleRow.symbol == symbol,
                        ResearchTimeframeCandleRow.timeframe == timeframe.value)
                 .order_by(ResearchTimeframeCandleRow.open_time.desc()).limit(limit))
        async with self._sessions() as session:
            rows = (await session.scalars(query)).all()
        return tuple(reversed([self._decode(row, AggregatedCandle) for row in rows]))

    async def aggregate_records(self):
        query = select(ResearchTimeframeCandleRow).order_by(
            ResearchTimeframeCandleRow.timeframe,
            ResearchTimeframeCandleRow.symbol,
            ResearchTimeframeCandleRow.open_time,
        )
        async with self._sessions() as session:
            rows = (await session.scalars(query)).all()
        return tuple(self._decode(row, AggregatedCandle) for row in rows)

    async def latest_market_snapshots(self, *, limit=5):
        query = (select(ResearchMarketSnapshotRow)
                 .order_by(ResearchMarketSnapshotRow.as_of.desc()).limit(limit))
        async with self._sessions() as session:
            rows = (await session.scalars(query)).all()
        return tuple(reversed([self._decode(row, MarketResearchSnapshot) for row in rows]))

    async def snapshot_summary(self):
        async with self._sessions() as session:
            count, latest = (await session.execute(select(
                func.count(ResearchSymbolSnapshotRow.snapshot_id),
                func.max(ResearchSymbolSnapshotRow.as_of),
            ))).one()
            duplicate_groups = len((await session.execute(
                select(ResearchSymbolSnapshotRow.symbol, ResearchSymbolSnapshotRow.as_of)
                .group_by(ResearchSymbolSnapshotRow.symbol, ResearchSymbolSnapshotRow.as_of)
                .having(func.count(ResearchSymbolSnapshotRow.snapshot_id) > 1)
            )).all())
        return {"stored_symbol_snapshots": count, "latest_snapshot_at": latest,
                "duplicate_symbol_as_of_groups": duplicate_groups}

    @staticmethod
    def _decode(row, model):
        if row.compression != "zlib-6":
            raise ValueError("unsupported research evidence compression")
        raw = zlib.decompress(row.payload)
        if len(raw) != row.uncompressed_bytes:
            raise ValueError("research evidence payload size mismatch")
        return model.model_validate_json(raw)
