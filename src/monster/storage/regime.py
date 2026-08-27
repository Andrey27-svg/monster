from __future__ import annotations

import gzip
import json
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from monster.common.fingerprint import canonical_value, fingerprint
from monster.regime.models import RegimeShockObservation
from monster.storage.models import RegimeShockObservationRow


def _encode(observation: RegimeShockObservation) -> tuple[bytes, int]:
    raw = json.dumps(
        canonical_value(observation),
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return gzip.compress(raw, compresslevel=6, mtime=0), len(raw)


def _decode(payload: bytes) -> RegimeShockObservation:
    value = RegimeShockObservation.model_validate(json.loads(gzip.decompress(payload)))
    expected = fingerprint(
        {
            "regime": value.regime.snapshot_fingerprint,
            "shock": value.shock.snapshot_fingerprint,
            "dataset": value.dataset_fingerprint,
            "manifest": value.manifest_fingerprint,
        }
    )
    if expected != value.observation_fingerprint:
        raise ValueError("regime/shock observation fingerprint mismatch")
    return value


class SQLAlchemyRegimeShockRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def save(self, observation: RegimeShockObservation) -> bool:
        compressed, raw_size = _encode(observation)
        values = {
            "observation_fingerprint": observation.observation_fingerprint,
            "as_of": observation.regime.as_of,
            "regime_version": observation.regime.version,
            "shock_version": observation.shock.version,
            "config_fingerprint": observation.regime.config_fingerprint,
            "regime_fingerprint": observation.regime.snapshot_fingerprint,
            "shock_fingerprint": observation.shock.snapshot_fingerprint,
            "regime_state": observation.regime.regime.value,
            "shock_state": observation.shock.state.value,
            "dataset_fingerprint": observation.dataset_fingerprint,
            "manifest_fingerprint": observation.manifest_fingerprint,
            "compression": "gzip-6-mtime0",
            "payload": compressed,
            "uncompressed_bytes": raw_size,
        }
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind is not None else ""
            if dialect == "postgresql":
                statement = postgresql_insert(RegimeShockObservationRow).values(**values)
            elif dialect == "sqlite":
                statement = sqlite_insert(RegimeShockObservationRow).values(**values)
            else:
                raise RuntimeError("regime audit requires PostgreSQL or SQLite")
            statement = statement.on_conflict_do_nothing(
                index_elements=["observation_fingerprint"]
            )
            result = await session.execute(statement)
            return bool(result.rowcount)

    async def latest(self) -> RegimeShockObservation | None:
        query = (
            select(RegimeShockObservationRow)
            .order_by(
                RegimeShockObservationRow.as_of.desc(),
                RegimeShockObservationRow.observation_fingerprint.desc(),
            )
            .limit(1)
        )
        async with self._sessions() as session:
            row = await session.scalar(query)
        return _decode(row.payload) if row is not None else None

    async def history(
        self,
        *,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        limit: int = 1000,
    ) -> list[RegimeShockObservation]:
        if not 1 <= limit <= 10000:
            raise ValueError("history limit must be between 1 and 10000")
        query = select(RegimeShockObservationRow)
        if start_time is not None:
            query = query.where(RegimeShockObservationRow.as_of >= start_time)
        if end_time is not None:
            query = query.where(RegimeShockObservationRow.as_of < end_time)
        query = query.order_by(RegimeShockObservationRow.as_of.asc()).limit(limit)
        async with self._sessions() as session:
            rows = list((await session.scalars(query)).all())
        return [_decode(row.payload) for row in rows]
