from __future__ import annotations

from datetime import datetime
from typing import Protocol

from monster.observability.coverage_models import (
    ProvenanceEvidence,
    RuntimeSessionEvidence,
    RuntimeTransitionEvidence,
)


class CoverageEvidenceRepository(Protocol):
    async def list_sessions(
        self, *, start_at: datetime, end_at: datetime
    ) -> tuple[RuntimeSessionEvidence, ...]: ...

    async def list_transitions(
        self, session_ids: tuple[str, ...]
    ) -> tuple[RuntimeTransitionEvidence, ...]: ...

    async def list_provenance(
        self, *, start_at: datetime, end_at: datetime
    ) -> tuple[ProvenanceEvidence, ...]: ...


class InMemoryCoverageEvidenceRepository:
    def __init__(
        self,
        *,
        sessions: tuple[RuntimeSessionEvidence, ...] = (),
        transitions: tuple[RuntimeTransitionEvidence, ...] = (),
        provenance: tuple[ProvenanceEvidence, ...] = (),
    ) -> None:
        self.sessions = sessions
        self.transitions = transitions
        self.provenance = provenance

    async def list_sessions(self, *, start_at, end_at):
        return tuple(
            item for item in self.sessions
            if item.started_at < end_at
            and (item.ended_at or item.last_heartbeat) > start_at
        )

    async def list_transitions(self, session_ids):
        selected = set(session_ids)
        return tuple(item for item in self.transitions if item.session_id in selected)

    async def list_provenance(self, *, start_at, end_at):
        return tuple(
            item for item in self.provenance
            if item.event_start < end_at and item.event_end > start_at
        )
