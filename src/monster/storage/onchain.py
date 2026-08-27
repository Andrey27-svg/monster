from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from monster.onchain.models import (
    EVIDENCE_TYPES,
    EntityMapping,
    InfluenceEntity,
    ProjectDocumentVersion,
    SourceAuditRecord,
)
from monster.onchain.repository import evidence_assets
from monster.storage.models import (
    ResearchEntityMappingRow,
    ResearchInfluenceEntityRow,
    ResearchIntelligenceEvidenceRow,
    ResearchProjectDocumentRow,
    ResearchSourceAuditRow,
)


def _payload(value) -> dict[str, object]:
    return json.loads(value.model_dump_json())


class SQLAlchemyResearchIntelligenceRepository:
    """Append-only point-in-time storage for Phase 9.5 research evidence."""

    def __init__(self, sessions) -> None:
        self._sessions = sessions

    @staticmethod
    def _insert(dialect: str, row, values):
        if dialect == "postgresql":
            return pg_insert(row).values(**values)
        if dialect == "sqlite":
            return sqlite_insert(row).values(**values)
        raise RuntimeError("research intelligence requires PostgreSQL or SQLite")

    async def _append(self, row, fingerprint: str, values: dict[str, object]) -> bool:
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind else ""
            result = await session.execute(
                self._insert(dialect, row, values).on_conflict_do_nothing()
            )
            if not result.rowcount:
                existing = await session.get(row, fingerprint)
                if existing is None or existing.payload != values["payload"]:
                    raise ValueError("immutable research intelligence conflict")
            return bool(result.rowcount)

    async def append_evidence(self, value) -> bool:
        return await self._append(ResearchIntelligenceEvidenceRow, value.fingerprint, {
            "fingerprint": value.fingerprint,
            "evidence_type": type(value).__name__,
            "asset_ids": list(evidence_assets(value)),
            "observed_at": value.observed_at,
            "recorded_at": value.recorded_at,
            "ingestion_mode": value.ingestion_mode.value,
            "source": value.source,
            "payload": _payload(value),
        })

    async def list_evidence(self, *, asset_id=None, as_of=None):
        query = select(ResearchIntelligenceEvidenceRow)
        if as_of is not None:
            query = query.where(ResearchIntelligenceEvidenceRow.observed_at <= as_of)
        query = query.order_by(
            ResearchIntelligenceEvidenceRow.observed_at,
            ResearchIntelligenceEvidenceRow.fingerprint,
        )
        async with self._sessions() as session:
            rows = (await session.scalars(query)).all()
        if asset_id is not None:
            rows = [row for row in rows if asset_id in row.asset_ids]
        return tuple(EVIDENCE_TYPES[row.evidence_type].model_validate(row.payload) for row in rows)

    async def append_entity_mapping(self, value: EntityMapping) -> bool:
        return await self._append(ResearchEntityMappingRow, value.fingerprint, {
            "fingerprint": value.fingerprint, "chain": value.chain,
            "address": value.address, "entity_id": value.entity_id,
            "entity_type": value.entity_type.value,
            "effective_from": value.effective_from, "effective_to": value.effective_to,
            "observed_at": value.observed_at, "payload": _payload(value),
        })

    async def list_entity_mappings(self, *, chain=None, address=None, as_of=None):
        query = select(ResearchEntityMappingRow)
        if chain is not None:
            query = query.where(ResearchEntityMappingRow.chain == chain)
        if address is not None:
            query = query.where(ResearchEntityMappingRow.address == address)
        if as_of is not None:
            query = query.where(
                ResearchEntityMappingRow.observed_at <= as_of,
                ResearchEntityMappingRow.effective_from <= as_of,
                (ResearchEntityMappingRow.effective_to.is_(None) |
                 (ResearchEntityMappingRow.effective_to > as_of)),
            )
        query = query.order_by(ResearchEntityMappingRow.observed_at,
                               ResearchEntityMappingRow.fingerprint)
        async with self._sessions() as session:
            rows = (await session.scalars(query)).all()
        return tuple(EntityMapping.model_validate(row.payload) for row in rows)

    async def append_influence(self, value: InfluenceEntity) -> bool:
        return await self._append(ResearchInfluenceEntityRow, value.fingerprint, {
            "fingerprint": value.fingerprint, "entity_id": value.entity_id,
            "entity_type": value.entity_type.value,
            "related_assets": list(value.related_assets),
            "observed_at": value.observed_at, "payload": _payload(value),
        })

    async def list_influence(self, *, asset_id=None, as_of=None):
        query = select(ResearchInfluenceEntityRow)
        if as_of is not None:
            query = query.where(ResearchInfluenceEntityRow.observed_at <= as_of)
        query = query.order_by(ResearchInfluenceEntityRow.observed_at,
                               ResearchInfluenceEntityRow.fingerprint)
        async with self._sessions() as session:
            rows = (await session.scalars(query)).all()
        if asset_id is not None:
            rows = [row for row in rows if asset_id in row.related_assets]
        return tuple(InfluenceEntity.model_validate(row.payload) for row in rows)

    async def append_document(self, value: ProjectDocumentVersion) -> bool:
        return await self._append(ResearchProjectDocumentRow, value.fingerprint, {
            "fingerprint": value.fingerprint, "project_id": value.project_id,
            "asset_id": value.asset_id, "version": value.version,
            "observed_at": value.observed_at, "content_hash": value.content_hash,
            "payload": _payload(value),
        })

    async def list_documents(self, *, asset_id=None, as_of=None):
        query = select(ResearchProjectDocumentRow)
        if asset_id is not None:
            query = query.where(ResearchProjectDocumentRow.asset_id == asset_id)
        if as_of is not None:
            query = query.where(ResearchProjectDocumentRow.observed_at <= as_of)
        query = query.order_by(ResearchProjectDocumentRow.observed_at,
                               ResearchProjectDocumentRow.fingerprint)
        async with self._sessions() as session:
            rows = (await session.scalars(query)).all()
        return tuple(ProjectDocumentVersion.model_validate(row.payload) for row in rows)

    async def append_source_audit(self, value: SourceAuditRecord) -> bool:
        return await self._append(ResearchSourceAuditRow, value.fingerprint, {
            "fingerprint": value.fingerprint, "provider": value.provider,
            "access_class": value.access_class.value, "activated": value.activated,
            "checked_at": value.checked_at, "payload": _payload(value),
        })

    async def list_source_audit(self):
        query = select(ResearchSourceAuditRow).order_by(
            ResearchSourceAuditRow.provider, ResearchSourceAuditRow.checked_at
        )
        async with self._sessions() as session:
            rows = (await session.scalars(query)).all()
        return tuple(SourceAuditRecord.model_validate(row.payload) for row in rows)
