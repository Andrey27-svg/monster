from __future__ import annotations

import asyncio
from typing import Protocol

from monster.integrity.models import ForwardNCheckpoint, ForwardTrialEvent


class ForwardIntegrityRepository(Protocol):
    async def append_event(self, value: ForwardTrialEvent) -> bool: ...
    async def list_events(self, experiment_id: str) -> list[ForwardTrialEvent]: ...
    async def append_checkpoint(self, value: ForwardNCheckpoint) -> bool: ...
    async def list_checkpoints(self, experiment_id: str) -> list[ForwardNCheckpoint]: ...


class InMemoryForwardIntegrityRepository:
    def __init__(self) -> None:
        self.events: dict[str, ForwardTrialEvent] = {}
        self.checkpoints: dict[str, ForwardNCheckpoint] = {}
        self._lock = asyncio.Lock()

    @staticmethod
    def _put(values: dict, key: str, value) -> bool:
        current = values.get(key)
        if current is not None:
            if current != value:
                raise ValueError("immutable integrity identity conflict")
            return False
        values[key] = value
        return True

    async def append_event(self, value: ForwardTrialEvent) -> bool:
        async with self._lock:
            same_experiment = [
                item for item in self.events.values()
                if item.experiment_id == value.experiment_id
            ]
            if same_experiment and value.sequence <= max(item.sequence for item in same_experiment):
                existing = self.events.get(value.event_id)
                if existing == value:
                    return False
                raise ValueError("forward trial ledger sequence must increase")
            return self._put(self.events, value.event_id, value)

    async def list_events(self, experiment_id: str) -> list[ForwardTrialEvent]:
        return sorted(
            (item for item in self.events.values() if item.experiment_id == experiment_id),
            key=lambda item: (item.sequence, item.recorded_at, item.event_id),
        )

    async def append_checkpoint(self, value: ForwardNCheckpoint) -> bool:
        async with self._lock:
            return self._put(self.checkpoints, value.checkpoint_id, value)

    async def list_checkpoints(self, experiment_id: str) -> list[ForwardNCheckpoint]:
        return sorted(
            (item for item in self.checkpoints.values() if item.experiment_id == experiment_id),
            key=lambda item: (item.recorded_at, item.ledger_last_sequence, item.checkpoint_id),
        )
