from __future__ import annotations

import gzip
import json

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from monster.agents.models import AgentAuditEvent, AgentOpinion, AgentResearchRun, ResearchConclusion
from monster.common.fingerprint import canonical_value
from monster.storage.models import AgentAuditEventRow, AgentConclusionRow, AgentOpinionRow, AgentResearchRunRow


def _encode(value) -> tuple[bytes, int]:
    raw = json.dumps(canonical_value(value), ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return gzip.compress(raw, compresslevel=6, mtime=0), len(raw)


def _decode(row, model):
    return model.model_validate(json.loads(gzip.decompress(row.payload)))


class SQLAlchemyAgentResearchRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    @staticmethod
    def _insert(dialect: str, row_type, values: dict):
        if dialect == "postgresql":
            return postgresql_insert(row_type).values(**values)
        if dialect == "sqlite":
            return sqlite_insert(row_type).values(**values)
        raise RuntimeError("agent research storage requires PostgreSQL or SQLite")

    async def _save_compressed(self, row_type, key: str, values: dict, value, model) -> bool:
        payload, raw_size = _encode(value)
        values.update(compression="gzip-6-mtime0", payload=payload, uncompressed_bytes=raw_size)
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind is not None else ""
            result = await session.execute(self._insert(dialect, row_type, values).on_conflict_do_nothing())
            if not result.rowcount:
                row = await session.get(row_type, key)
                if row is None or _decode(row, model) != value:
                    raise ValueError("immutable agent research payload conflict")
            return bool(result.rowcount)

    async def save_run(self, value: AgentResearchRun) -> bool:
        return await self._save_compressed(AgentResearchRunRow, value.run_id, {
            "run_id": value.run_id, "subject_type": value.subject_type,
            "subject_id": value.subject_id, "analysis_time": value.analysis_time,
            "analysis_mode": value.analysis_mode.value, "knowledge_mode": value.knowledge_mode.value,
            "status": value.status.value, "bundle_fingerprint": value.bundle_fingerprint,
            "provider_config_fingerprint": value.provider_config_fingerprint,
            "started_at": value.started_at, "completed_at": value.completed_at,
            "fingerprint": value.fingerprint,
        }, value, AgentResearchRun)

    async def save_opinion(self, value: AgentOpinion) -> bool:
        return await self._save_compressed(AgentOpinionRow, value.opinion_id, {
            "opinion_id": value.opinion_id, "run_id": value.run_id,
            "agent_role": value.agent_role.value, "status": value.status.value,
            "strength": value.strength.value, "input_fingerprint": value.input_fingerprint,
            "output_fingerprint": value.output_fingerprint,
        }, value, AgentOpinion)

    async def save_conclusion(self, value: ResearchConclusion) -> bool:
        return await self._save_compressed(AgentConclusionRow, value.conclusion_id, {
            "conclusion_id": value.conclusion_id, "run_id": value.run_id,
            "overall_state": value.overall_state.value,
            "evidence_strength": value.evidence_strength.value, "fingerprint": value.fingerprint,
        }, value, ResearchConclusion)

    async def append_audit(self, value: AgentAuditEvent) -> bool:
        values = {
            "audit_id": value.audit_id, "run_id": value.run_id,
            "event_type": value.event_type, "occurred_at": value.occurred_at,
            "object_id": value.object_id, "fingerprint": value.fingerprint,
            "payload": value.model_dump(mode="json"),
        }
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind is not None else ""
            result = await session.execute(self._insert(dialect, AgentAuditEventRow, values).on_conflict_do_nothing())
            if not result.rowcount:
                row = await session.get(AgentAuditEventRow, value.audit_id)
                if row is None or AgentAuditEvent.model_validate(row.payload) != value:
                    raise ValueError("immutable agent audit conflict")
            return bool(result.rowcount)

    async def get_run(self, run_id: str) -> AgentResearchRun | None:
        async with self._sessions() as session:
            row = await session.get(AgentResearchRunRow, run_id)
        return _decode(row, AgentResearchRun) if row else None

    async def list_runs(self, *, limit: int = 100) -> list[AgentResearchRun]:
        if not 1 <= limit <= 1000:
            raise ValueError("agent run limit must be between 1 and 1000")
        query = select(AgentResearchRunRow).order_by(AgentResearchRunRow.completed_at.desc(), AgentResearchRunRow.run_id).limit(limit)
        async with self._sessions() as session:
            rows = list((await session.scalars(query)).all())
        return [_decode(row, AgentResearchRun) for row in rows]

    async def list_opinions(self, run_id: str) -> list[AgentOpinion]:
        query = select(AgentOpinionRow).where(AgentOpinionRow.run_id == run_id).order_by(AgentOpinionRow.agent_role)
        async with self._sessions() as session:
            rows = list((await session.scalars(query)).all())
        return [_decode(row, AgentOpinion) for row in rows]

    async def get_conclusion(self, run_id: str) -> ResearchConclusion | None:
        query = select(AgentConclusionRow).where(AgentConclusionRow.run_id == run_id)
        async with self._sessions() as session:
            row = await session.scalar(query)
        return _decode(row, ResearchConclusion) if row else None

    async def list_audit(self, run_id: str) -> list[AgentAuditEvent]:
        query = select(AgentAuditEventRow).where(AgentAuditEventRow.run_id == run_id).order_by(AgentAuditEventRow.occurred_at, AgentAuditEventRow.audit_id)
        async with self._sessions() as session:
            rows = list((await session.scalars(query)).all())
        return [AgentAuditEvent.model_validate(row.payload) for row in rows]

