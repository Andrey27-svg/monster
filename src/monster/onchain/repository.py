from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Protocol

from monster.onchain.models import (
    EntityMapping,
    EvidenceValue,
    InfluenceEntity,
    ProjectDocumentVersion,
    SourceAuditRecord,
)


class ResearchIntelligenceRepository(Protocol):
    async def append_evidence(self, value: EvidenceValue) -> bool: ...
    async def list_evidence(
        self, *, asset_id: str | None = None, as_of: datetime | None = None
    ) -> tuple[EvidenceValue, ...]: ...
    async def append_entity_mapping(self, value: EntityMapping) -> bool: ...
    async def list_entity_mappings(
        self, *, chain: str | None = None, address: str | None = None,
        as_of: datetime | None = None,
    ) -> tuple[EntityMapping, ...]: ...
    async def append_influence(self, value: InfluenceEntity) -> bool: ...
    async def list_influence(
        self, *, asset_id: str | None = None, as_of: datetime | None = None
    ) -> tuple[InfluenceEntity, ...]: ...
    async def append_document(self, value: ProjectDocumentVersion) -> bool: ...
    async def list_documents(
        self, *, asset_id: str | None = None, as_of: datetime | None = None
    ) -> tuple[ProjectDocumentVersion, ...]: ...
    async def append_source_audit(self, value: SourceAuditRecord) -> bool: ...
    async def list_source_audit(self) -> tuple[SourceAuditRecord, ...]: ...


def evidence_assets(value: EvidenceValue) -> tuple[str, ...]:
    if hasattr(value, "asset_id"):
        return (str(value.asset_id),)
    if hasattr(value, "asset_ids"):
        return tuple(str(item) for item in value.asset_ids)
    return ()


def evidence_observed_at(value: EvidenceValue) -> datetime:
    return value.observed_at


class InMemoryResearchIntelligenceRepository:
    def __init__(self) -> None:
        self.evidence: dict[str, EvidenceValue] = {}
        self.mappings: dict[str, EntityMapping] = {}
        self.influence: dict[str, InfluenceEntity] = {}
        self.documents: dict[str, ProjectDocumentVersion] = {}
        self.sources: dict[str, SourceAuditRecord] = {}
        self._lock = asyncio.Lock()

    @staticmethod
    def _append(store: dict[str, object], value) -> bool:
        existing = store.get(value.fingerprint)
        if existing is not None and existing != value:
            raise ValueError("immutable research intelligence conflict")
        store[value.fingerprint] = value
        return existing is None

    async def append_evidence(self, value: EvidenceValue) -> bool:
        async with self._lock:
            return self._append(self.evidence, value)

    async def list_evidence(
        self, *, asset_id: str | None = None, as_of: datetime | None = None
    ) -> tuple[EvidenceValue, ...]:
        values = self.evidence.values()
        if asset_id is not None:
            values = (item for item in values if asset_id in evidence_assets(item))
        if as_of is not None:
            values = (item for item in values if evidence_observed_at(item) <= as_of)
        return tuple(sorted(values, key=lambda item: (item.observed_at, item.fingerprint)))

    async def append_entity_mapping(self, value: EntityMapping) -> bool:
        async with self._lock:
            return self._append(self.mappings, value)

    async def list_entity_mappings(
        self, *, chain: str | None = None, address: str | None = None,
        as_of: datetime | None = None,
    ) -> tuple[EntityMapping, ...]:
        values = self.mappings.values()
        if chain is not None:
            values = (item for item in values if item.chain == chain)
        if address is not None:
            values = (item for item in values if item.address == address)
        if as_of is not None:
            values = (
                item for item in values
                if item.observed_at <= as_of
                and item.effective_from <= as_of
                and (item.effective_to is None or as_of < item.effective_to)
            )
        return tuple(sorted(values, key=lambda item: (item.observed_at, item.fingerprint)))

    async def append_influence(self, value: InfluenceEntity) -> bool:
        async with self._lock:
            return self._append(self.influence, value)

    async def list_influence(
        self, *, asset_id: str | None = None, as_of: datetime | None = None
    ) -> tuple[InfluenceEntity, ...]:
        values = self.influence.values()
        if asset_id is not None:
            values = (item for item in values if asset_id in item.related_assets)
        if as_of is not None:
            values = (item for item in values if item.observed_at <= as_of)
        return tuple(sorted(values, key=lambda item: (item.observed_at, item.fingerprint)))

    async def append_document(self, value: ProjectDocumentVersion) -> bool:
        async with self._lock:
            return self._append(self.documents, value)

    async def list_documents(
        self, *, asset_id: str | None = None, as_of: datetime | None = None
    ) -> tuple[ProjectDocumentVersion, ...]:
        values = self.documents.values()
        if asset_id is not None:
            values = (item for item in values if item.asset_id == asset_id)
        if as_of is not None:
            values = (item for item in values if item.observed_at <= as_of)
        return tuple(sorted(values, key=lambda item: (item.observed_at, item.fingerprint)))

    async def append_source_audit(self, value: SourceAuditRecord) -> bool:
        async with self._lock:
            return self._append(self.sources, value)

    async def list_source_audit(self) -> tuple[SourceAuditRecord, ...]:
        return tuple(sorted(self.sources.values(), key=lambda item: item.provider))
