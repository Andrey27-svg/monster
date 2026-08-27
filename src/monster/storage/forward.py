from __future__ import annotations

import gzip
import json

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from monster.common.fingerprint import canonical_value
from monster.forward.models import (
    ForwardAuditEvent,
    ForwardAutopsyLink,
    ForwardExperiment,
    ForwardMilestone,
    ForwardTradeEnrollment,
    ForwardTradeResult,
)
from monster.storage.models import (
    ForwardAuditEventRow,
    ForwardAutopsyLinkRow,
    ForwardExperimentRow,
    ForwardMilestoneRow,
    ForwardTradeEnrollmentRow,
    ForwardTradeResultRow,
)


def _encode(value) -> tuple[bytes, int]:
    raw = json.dumps(canonical_value(value), ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
    return gzip.compress(raw, compresslevel=6, mtime=0), len(raw)


def _decode(row, model):
    return model.model_validate(json.loads(gzip.decompress(row.payload)))


class SQLAlchemyForwardRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    @staticmethod
    def _insert(dialect: str, row_type, values: dict):
        if dialect == "postgresql":
            return postgresql_insert(row_type).values(**values)
        if dialect == "sqlite":
            return sqlite_insert(row_type).values(**values)
        raise RuntimeError("forward storage requires PostgreSQL or SQLite")

    async def _save_compressed(self, row_type, key: str, values: dict, value, model) -> bool:
        payload, raw_size = _encode(value)
        values.update(compression="gzip-6-mtime0", payload=payload, uncompressed_bytes=raw_size)
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind is not None else ""
            statement = self._insert(dialect, row_type, values).on_conflict_do_nothing()
            result = await session.execute(statement)
            if not result.rowcount:
                row = await session.get(row_type, key)
                if row is None or _decode(row, model) != value:
                    raise ValueError("immutable forward payload conflict")
            return bool(result.rowcount)

    async def save_experiment(self, value: ForwardExperiment) -> bool:
        return await self._save_compressed(ForwardExperimentRow, value.experiment_revision_id, {
            "experiment_revision_id": value.experiment_revision_id,
            "experiment_id": value.experiment_id,
            "previous_revision_id": value.previous_revision_id,
            "revision": value.revision,
            "name": value.name,
            "state": value.state.value,
            "account_id": value.account_id,
            "cohort_id": value.cohort_id,
            "created_at": value.created_at,
            "sealed_at": value.sealed_at,
            "config_fingerprint": value.config_fingerprint,
            "fingerprint": value.fingerprint,
        }, value, ForwardExperiment)

    async def latest_experiment(self, experiment_id: str) -> ForwardExperiment | None:
        query = select(ForwardExperimentRow).where(ForwardExperimentRow.experiment_id == experiment_id).order_by(ForwardExperimentRow.revision.desc()).limit(1)
        async with self._sessions() as session:
            row = await session.scalar(query)
        return _decode(row, ForwardExperiment) if row else None

    async def list_experiments(self) -> list[ForwardExperiment]:
        async with self._sessions() as session:
            rows = list((await session.scalars(select(ForwardExperimentRow).order_by(ForwardExperimentRow.created_at, ForwardExperimentRow.revision))).all())
        latest = {}
        for row in rows:
            value = _decode(row, ForwardExperiment)
            latest[value.experiment_id] = value
        return list(latest.values())

    async def save_enrollment(self, value: ForwardTradeEnrollment) -> bool:
        return await self._save_compressed(ForwardTradeEnrollmentRow, value.enrollment_id, {
            "enrollment_id": value.enrollment_id,
            "experiment_id": value.experiment_id,
            "experiment_revision_id": value.experiment_revision_id,
            "cohort_id": value.cohort_id,
            "candidate_id": value.candidate_id,
            "trade_id": value.trade_id,
            "account_id": value.account_id,
            "symbol": value.symbol.value,
            "entry_time": value.entry_time,
            "eligible": value.eligible,
            "exclusion_reason": value.exclusion_reason.value if value.exclusion_reason else None,
            "status": value.status.value,
            "fingerprint": value.fingerprint,
        }, value, ForwardTradeEnrollment)

    async def get_enrollment(self, enrollment_id: str) -> ForwardTradeEnrollment | None:
        async with self._sessions() as session:
            row = await session.get(ForwardTradeEnrollmentRow, enrollment_id)
        return _decode(row, ForwardTradeEnrollment) if row else None

    async def list_enrollments(self, experiment_id: str) -> list[ForwardTradeEnrollment]:
        query = select(ForwardTradeEnrollmentRow).where(ForwardTradeEnrollmentRow.experiment_id == experiment_id).order_by(ForwardTradeEnrollmentRow.entry_time, ForwardTradeEnrollmentRow.enrollment_id)
        async with self._sessions() as session:
            rows = list((await session.scalars(query)).all())
        return [_decode(row, ForwardTradeEnrollment) for row in rows]

    async def save_result(self, value: ForwardTradeResult) -> bool:
        payload, raw_size = _encode(value)
        values = {
            "result_id": value.result_id, "enrollment_id": value.enrollment_id,
            "experiment_id": value.experiment_id, "trade_id": value.trade_id,
            "exit_time": value.exit_time, "gross_pnl_rub": value.gross_pnl_rub,
            "fees_rub": value.fees_rub, "net_pnl_rub": value.net_pnl_rub,
            "fingerprint": value.fingerprint, "compression": "gzip-6-mtime0",
            "payload": payload, "uncompressed_bytes": raw_size,
        }
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind is not None else ""
            result = await session.execute(self._insert(dialect, ForwardTradeResultRow, values).on_conflict_do_nothing())
            if not result.rowcount:
                row = await session.scalar(select(ForwardTradeResultRow).where(ForwardTradeResultRow.enrollment_id == value.enrollment_id))
                if row is None or _decode(row, ForwardTradeResult) != value:
                    raise ValueError("immutable forward result conflict")
            return bool(result.rowcount)

    async def get_result(self, enrollment_id: str) -> ForwardTradeResult | None:
        async with self._sessions() as session:
            row = await session.scalar(select(ForwardTradeResultRow).where(ForwardTradeResultRow.enrollment_id == enrollment_id))
        return _decode(row, ForwardTradeResult) if row else None

    async def list_results(self, experiment_id: str) -> list[ForwardTradeResult]:
        query = select(ForwardTradeResultRow).where(ForwardTradeResultRow.experiment_id == experiment_id).order_by(ForwardTradeResultRow.exit_time, ForwardTradeResultRow.result_id)
        async with self._sessions() as session:
            rows = list((await session.scalars(query)).all())
        return [_decode(row, ForwardTradeResult) for row in rows]

    async def _save_json(self, row_type, key: str, values: dict, value) -> bool:
        values["payload"] = value.model_dump(mode="json")
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind is not None else ""
            result = await session.execute(self._insert(dialect, row_type, values).on_conflict_do_nothing())
            if not result.rowcount:
                row = await session.get(row_type, key)
                if row is None or type(value).model_validate(row.payload) != value:
                    raise ValueError("immutable forward event conflict")
            return bool(result.rowcount)

    async def save_autopsy_link(self, value: ForwardAutopsyLink) -> bool:
        return await self._save_json(ForwardAutopsyLinkRow, value.link_id, {
            "link_id": value.link_id, "enrollment_id": value.enrollment_id,
            "trade_id": value.trade_id, "state": value.state.value,
            "analysis_mode": value.analysis_mode, "autopsy_id": value.autopsy_id,
            "experience_id": value.experience_id, "attempt": value.attempt,
            "created_at": value.created_at, "fingerprint": value.fingerprint,
        }, value)

    async def list_autopsy_links(self, experiment_id: str) -> list[ForwardAutopsyLink]:
        query = select(ForwardAutopsyLinkRow).join(ForwardTradeEnrollmentRow, ForwardTradeEnrollmentRow.enrollment_id == ForwardAutopsyLinkRow.enrollment_id).where(ForwardTradeEnrollmentRow.experiment_id == experiment_id).order_by(ForwardAutopsyLinkRow.created_at, ForwardAutopsyLinkRow.link_id)
        async with self._sessions() as session:
            rows = list((await session.scalars(query)).all())
        return [ForwardAutopsyLink.model_validate(row.payload) for row in rows]

    async def save_milestone(self, value: ForwardMilestone) -> bool:
        return await self._save_json(ForwardMilestoneRow, value.milestone_id, {
            "milestone_id": value.milestone_id, "experiment_id": value.experiment_id,
            "completed_trades": value.completed_trades, "reached_at": value.reached_at,
            "report_fingerprint": value.report_fingerprint, "fingerprint": value.fingerprint,
        }, value)

    async def list_milestones(self, experiment_id: str) -> list[ForwardMilestone]:
        query = select(ForwardMilestoneRow).where(ForwardMilestoneRow.experiment_id == experiment_id).order_by(ForwardMilestoneRow.completed_trades)
        async with self._sessions() as session:
            rows = list((await session.scalars(query)).all())
        return [ForwardMilestone.model_validate(row.payload) for row in rows]

    async def append_audit(self, value: ForwardAuditEvent) -> bool:
        return await self._save_json(ForwardAuditEventRow, value.audit_id, {
            "audit_id": value.audit_id, "experiment_id": value.experiment_id,
            "event_type": value.event_type.value, "occurred_at": value.occurred_at,
            "object_id": value.object_id, "fingerprint": value.fingerprint,
        }, value)

    async def list_audit(self, experiment_id: str) -> list[ForwardAuditEvent]:
        query = select(ForwardAuditEventRow).where(ForwardAuditEventRow.experiment_id == experiment_id).order_by(ForwardAuditEventRow.occurred_at, ForwardAuditEventRow.audit_id)
        async with self._sessions() as session:
            rows = list((await session.scalars(query)).all())
        return [ForwardAuditEvent.model_validate(row.payload) for row in rows]

