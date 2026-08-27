from __future__ import annotations

import asyncio
from typing import Protocol

from monster.autopsy.models import AutopsyAuditEvent, ExperienceRecord, TradeAutopsy


class AutopsyRepository(Protocol):
    async def save_autopsy(self, value: TradeAutopsy) -> bool: ...
    async def save_experience(self, value: ExperienceRecord) -> bool: ...
    async def append_audit(self, value: AutopsyAuditEvent) -> bool: ...
    async def get_autopsy(self, autopsy_id: str) -> TradeAutopsy | None: ...
    async def latest_for_logical(self, logical_autopsy_id: str) -> TradeAutopsy | None: ...
    async def list_autopsies(self, *, limit: int = 1000) -> list[TradeAutopsy]: ...
    async def list_experiences(self, *, limit: int = 1000) -> list[ExperienceRecord]: ...


class InMemoryAutopsyRepository:
    def __init__(self) -> None:
        self.autopsies: dict[str, TradeAutopsy] = {}
        self.experiences: dict[str, ExperienceRecord] = {}
        self.audit: dict[str, AutopsyAuditEvent] = {}
        self._lock = asyncio.Lock()

    async def save_autopsy(self, value: TradeAutopsy) -> bool:
        async with self._lock:
            existing = self.autopsies.get(value.autopsy_id)
            if existing is not None:
                if existing != value:
                    raise ValueError("immutable autopsy conflict")
                return False
            self.autopsies[value.autopsy_id] = value
            return True

    async def save_experience(self, value: ExperienceRecord) -> bool:
        async with self._lock:
            existing = self.experiences.get(value.experience_id)
            if existing is not None:
                if existing != value:
                    raise ValueError("immutable experience conflict")
                return False
            self.experiences[value.experience_id] = value
            return True

    async def append_audit(self, value: AutopsyAuditEvent) -> bool:
        async with self._lock:
            existing = self.audit.get(value.audit_id)
            if existing is not None:
                if existing != value:
                    raise ValueError("immutable autopsy audit conflict")
                return False
            self.audit[value.audit_id] = value
            return True

    async def get_autopsy(self, autopsy_id: str) -> TradeAutopsy | None:
        return self.autopsies.get(autopsy_id)

    async def latest_for_logical(self, logical_autopsy_id: str) -> TradeAutopsy | None:
        values = [item for item in self.autopsies.values() if item.logical_autopsy_id == logical_autopsy_id]
        return max(values, key=lambda item: (item.revision, item.autopsy_id), default=None)

    async def list_autopsies(self, *, limit: int = 1000) -> list[TradeAutopsy]:
        if not 1 <= limit <= 10_000:
            raise ValueError("autopsy history limit must be between 1 and 10000")
        return sorted(self.autopsies.values(), key=lambda item: (item.entry_time, item.autopsy_id), reverse=True)[:limit]

    async def list_experiences(self, *, limit: int = 1000) -> list[ExperienceRecord]:
        if not 1 <= limit <= 10_000:
            raise ValueError("experience history limit must be between 1 and 10000")
        return sorted(self.experiences.values(), key=lambda item: item.experience_id)[:limit]

