from __future__ import annotations

import gzip
import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from monster.common.fingerprint import canonical_value
from monster.storage.models import StressAuditRow
from monster.stress.models import StressScenarioResult


def _encode(result: StressScenarioResult) -> tuple[bytes, int]:
    raw = json.dumps(
        canonical_value(result), ensure_ascii=True, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return gzip.compress(raw, compresslevel=6, mtime=0), len(raw)


def _decode(payload: bytes) -> StressScenarioResult:
    return StressScenarioResult.model_validate_json(gzip.decompress(payload))


class SQLAlchemyStressAuditRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def append(self, result: StressScenarioResult) -> bool:
        payload, raw_size = _encode(result)
        async with self._sessions() as session, session.begin():
            if await session.get(StressAuditRow, result.result_fingerprint) is not None:
                return False
            session.add(
                StressAuditRow(
                    result_fingerprint=result.result_fingerprint,
                    scenario_id=result.scenario_id,
                    scenario_fingerprint=result.scenario_fingerprint,
                    category=result.category.value,
                    status=result.status.value,
                    severity=result.severity.value,
                    violation_codes=list(result.violation_codes),
                    fix_version=result.fix_version,
                    compression="gzip-6-mtime-0",
                    payload=payload,
                    uncompressed_bytes=raw_size,
                )
            )
            await session.flush()
        return True

    async def history(self, *, limit: int = 1000) -> tuple[StressScenarioResult, ...]:
        query = (
            select(StressAuditRow)
            .order_by(StressAuditRow.created_at, StressAuditRow.result_fingerprint)
            .limit(limit)
        )
        async with self._sessions() as session:
            rows = (await session.scalars(query)).all()
        results = tuple(_decode(row.payload) for row in rows)
        for row, result in zip(rows, results):
            if row.result_fingerprint != result.result_fingerprint:
                raise ValueError("stress audit reconstruction fingerprint mismatch")
        return results
