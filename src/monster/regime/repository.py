from __future__ import annotations

from collections import deque
from datetime import datetime
from typing import Protocol

from monster.regime.models import RegimeShockObservation


class RegimeShockRepository(Protocol):
    async def save(self, observation: RegimeShockObservation) -> bool: ...

    async def latest(self) -> RegimeShockObservation | None: ...

    async def history(
        self,
        *,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        limit: int = 1000,
    ) -> list[RegimeShockObservation]: ...


class InMemoryRegimeShockRepository:
    def __init__(self, *, max_entries: int = 4096) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be positive")
        self._values: dict[str, RegimeShockObservation] = {}
        self._order: deque[str] = deque(maxlen=max_entries)

    async def save(self, observation: RegimeShockObservation) -> bool:
        key = observation.observation_fingerprint
        if key in self._values:
            return False
        if len(self._order) == self._order.maxlen:
            stale = self._order[0]
            self._values.pop(stale, None)
        self._order.append(key)
        self._values[key] = observation
        return True

    async def latest(self) -> RegimeShockObservation | None:
        return self._values[self._order[-1]] if self._order else None

    async def history(
        self,
        *,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        limit: int = 1000,
    ) -> list[RegimeShockObservation]:
        values = [self._values[key] for key in self._order]
        return [
            item
            for item in values
            if (start_time is None or item.regime.as_of >= start_time)
            and (end_time is None or item.regime.as_of < end_time)
        ][:limit]
