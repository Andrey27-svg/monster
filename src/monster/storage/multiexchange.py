from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from monster.common.fingerprint import canonical_value
from monster.market.models import Symbol
from monster.market.venue import CrossExchangeSnapshot
from monster.storage.models import CrossExchangeObservationRow


def _encode(snapshot: CrossExchangeSnapshot) -> tuple[bytes, int]:
    raw = json.dumps(
        canonical_value(snapshot),
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return gzip.compress(raw, compresslevel=6, mtime=0), len(raw)


def _decode(payload: bytes) -> CrossExchangeSnapshot:
    return CrossExchangeSnapshot.model_validate(json.loads(gzip.decompress(payload)))


class SQLAlchemyCrossExchangeSnapshotRepository:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        *,
        max_entries: int = 4096,
    ) -> None:
        if max_entries < 1:
            raise ValueError("cross-exchange audit max_entries must be positive")
        self._sessions = sessions
        self._max_entries = max_entries

    async def save(self, snapshot: CrossExchangeSnapshot) -> bool:
        compressed, raw_size = _encode(snapshot)
        values = {
            "snapshot_fingerprint": snapshot.snapshot_fingerprint,
            "snapshot_version": snapshot.snapshot_version,
            "config_version": snapshot.config_version,
            "config_fingerprint": snapshot.config_fingerprint,
            "symbol": snapshot.symbol.value,
            "as_of": snapshot.as_of,
            "consensus_state": snapshot.consensus_state.value,
            "anomaly_state": snapshot.anomaly_state.value,
            "source_fingerprints": {
                venue.value: value
                for venue, value in snapshot.source_fingerprints.items()
            },
            "compression": "gzip-6-mtime0",
            "payload": compressed,
            "uncompressed_bytes": raw_size,
        }
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind is not None else ""
            if dialect == "postgresql":
                statement = postgresql_insert(CrossExchangeObservationRow).values(**values)
            elif dialect == "sqlite":
                statement = sqlite_insert(CrossExchangeObservationRow).values(**values)
            else:
                raise RuntimeError("cross-exchange audit requires PostgreSQL or SQLite")
            statement = statement.on_conflict_do_nothing(
                index_elements=["snapshot_fingerprint"]
            )
            result = await session.execute(statement)
            inserted = bool(result.rowcount)
            if inserted:
                stale = (
                    select(CrossExchangeObservationRow.snapshot_fingerprint)
                    .order_by(
                        CrossExchangeObservationRow.as_of.desc(),
                        CrossExchangeObservationRow.snapshot_fingerprint.desc(),
                    )
                    .offset(self._max_entries)
                )
                await session.execute(
                    delete(CrossExchangeObservationRow).where(
                        CrossExchangeObservationRow.snapshot_fingerprint.in_(stale)
                    )
                )
            return inserted

    async def latest(self, symbol: Symbol) -> CrossExchangeSnapshot | None:
        query = (
            select(CrossExchangeObservationRow)
            .where(CrossExchangeObservationRow.symbol == symbol.value)
            .order_by(CrossExchangeObservationRow.as_of.desc())
            .limit(1)
        )
        async with self._sessions() as session:
            row = await session.scalar(query)
        return _decode(row.payload) if row is not None else None

    async def history(
        self,
        *,
        symbol: Symbol,
        start_time: datetime,
        end_time: datetime,
        limit: int = 10_000,
    ) -> list[CrossExchangeSnapshot]:
        if not 1 <= limit <= 10_000:
            raise ValueError("cross-exchange history limit must be between 1 and 10000")
        query = (
            select(CrossExchangeObservationRow)
            .where(
                CrossExchangeObservationRow.symbol == symbol.value,
                CrossExchangeObservationRow.as_of >= start_time,
                CrossExchangeObservationRow.as_of <= end_time,
            )
            .order_by(CrossExchangeObservationRow.as_of, CrossExchangeObservationRow.snapshot_fingerprint)
            .limit(limit)
        )
        async with self._sessions() as session:
            rows = list((await session.scalars(query)).all())
        return [_decode(row.payload) for row in rows]
