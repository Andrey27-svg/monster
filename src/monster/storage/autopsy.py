from __future__ import annotations

import gzip
import json

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from monster.autopsy.models import AutopsyAuditEvent, ExperienceRecord, TradeAutopsy
from monster.common.fingerprint import canonical_value
from monster.storage.models import AutopsyAuditEventRow, ExperienceRecordRow, TradeAutopsyRow


def _encode(value) -> tuple[bytes, int]:
    raw = json.dumps(canonical_value(value), ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return gzip.compress(raw, compresslevel=6, mtime=0), len(raw)


def _decode_autopsy(value: bytes) -> TradeAutopsy:
    return TradeAutopsy.model_validate(json.loads(gzip.decompress(value)))


def _decode_experience(value: bytes) -> ExperienceRecord:
    return ExperienceRecord.model_validate(json.loads(gzip.decompress(value)))


class SQLAlchemyAutopsyRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    @staticmethod
    def _insert(dialect: str, row_type, values: dict):
        if dialect == "postgresql":
            return postgresql_insert(row_type).values(**values)
        if dialect == "sqlite":
            return sqlite_insert(row_type).values(**values)
        raise RuntimeError("autopsy storage requires PostgreSQL or SQLite")

    async def save_autopsy(self, value: TradeAutopsy) -> bool:
        payload, raw_size = _encode(value)
        strongest = max(value.hypotheses, key=lambda item: (
            ("INSUFFICIENT", "VERY_WEAK", "WEAK", "MODERATE", "STRONG", "VERY_STRONG").index(item.strength.value),
            item.hypothesis_type.value,
        )).strength.value
        values = {
            "autopsy_id": value.autopsy_id, "logical_autopsy_id": value.logical_autopsy_id,
            "previous_revision_id": value.previous_revision_id, "revision": value.revision,
            "trade_id": value.trade_id, "account_id": value.account_id, "symbol": value.symbol.value,
            "entry_time": value.entry_time, "exit_time": value.exit_time,
            "analysis_mode": value.analysis_mode.value, "process_quality": value.process_quality.value,
            "outcome_quality": value.outcome_quality.value, "primary_attribution": value.primary_attribution.value,
            "evidence_strength": strongest, "state": value.state.value,
            "protocol_version": value.causal_protocol_version, "result_fingerprint": value.result_fingerprint,
            "compression": "gzip-6-mtime0", "payload": payload, "uncompressed_bytes": raw_size,
            "created_at": value.analysis_started_at,
        }
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind is not None else ""
            statement = self._insert(dialect, TradeAutopsyRow, values).on_conflict_do_nothing(index_elements=["autopsy_id"])
            result = await session.execute(statement)
            if not result.rowcount:
                row = await session.get(TradeAutopsyRow, value.autopsy_id)
                if row is None or _decode_autopsy(row.payload) != value:
                    raise ValueError("immutable autopsy conflict")
            return bool(result.rowcount)

    async def save_experience(self, value: ExperienceRecord) -> bool:
        payload, raw_size = _encode(value)
        values = {
            "experience_id": value.experience_id, "autopsy_id": value.autopsy_id,
            "trade_id": value.trade_id, "symbol": value.symbol.value,
            "process_quality": value.process_quality.value, "outcome_quality": value.outcome.value,
            "primary_attribution": value.primary_attribution.value,
            "evidence_strength": value.evidence_strength.value,
            "market_regime_at_entry": value.market_regime_at_entry, "shock_at_entry": value.shock_at_entry,
            "labels": [item.value for item in value.labels], "fingerprint": value.fingerprint,
            "compression": "gzip-6-mtime0", "payload": payload, "uncompressed_bytes": raw_size,
        }
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind is not None else ""
            statement = self._insert(dialect, ExperienceRecordRow, values).on_conflict_do_nothing(index_elements=["experience_id"])
            result = await session.execute(statement)
            return bool(result.rowcount)

    async def append_audit(self, value: AutopsyAuditEvent) -> bool:
        values = {
            "audit_id": value.audit_id, "autopsy_id": value.autopsy_id,
            "event_type": value.event_type, "occurred_at": value.occurred_at,
            "fingerprint": value.fingerprint, "payload": value.model_dump(mode="json"),
        }
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind is not None else ""
            statement = self._insert(dialect, AutopsyAuditEventRow, values).on_conflict_do_nothing(index_elements=["audit_id"])
            result = await session.execute(statement)
            return bool(result.rowcount)

    async def get_autopsy(self, autopsy_id: str) -> TradeAutopsy | None:
        async with self._sessions() as session:
            row = await session.get(TradeAutopsyRow, autopsy_id)
        return _decode_autopsy(row.payload) if row is not None else None

    async def latest_for_logical(self, logical_autopsy_id: str) -> TradeAutopsy | None:
        query = select(TradeAutopsyRow).where(TradeAutopsyRow.logical_autopsy_id == logical_autopsy_id).order_by(TradeAutopsyRow.revision.desc(), TradeAutopsyRow.autopsy_id.desc()).limit(1)
        async with self._sessions() as session:
            row = await session.scalar(query)
        return _decode_autopsy(row.payload) if row is not None else None

    async def list_autopsies(self, *, limit: int = 1000) -> list[TradeAutopsy]:
        if not 1 <= limit <= 10_000:
            raise ValueError("autopsy history limit must be between 1 and 10000")
        query = select(TradeAutopsyRow).order_by(TradeAutopsyRow.entry_time.desc(), TradeAutopsyRow.autopsy_id).limit(limit)
        async with self._sessions() as session:
            rows = list((await session.scalars(query)).all())
        return [_decode_autopsy(row.payload) for row in rows]

    async def list_experiences(self, *, limit: int = 1000) -> list[ExperienceRecord]:
        if not 1 <= limit <= 10_000:
            raise ValueError("experience history limit must be between 1 and 10000")
        query = select(ExperienceRecordRow).order_by(ExperienceRecordRow.experience_id).limit(limit)
        async with self._sessions() as session:
            rows = list((await session.scalars(query)).all())
        return [_decode_experience(row.payload) for row in rows]
