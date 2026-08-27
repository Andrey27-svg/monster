from __future__ import annotations

import asyncio
from typing import Protocol

from monster.stress.models import StressScenarioResult


class StressAuditRepository(Protocol):
    async def append(self, result: StressScenarioResult) -> bool: ...
    async def history(self, *, limit: int = 1000) -> tuple[StressScenarioResult, ...]: ...


class InMemoryStressAuditRepository:
    """Bounded hot audit. Refuses overflow rather than silently dropping failures."""

    def __init__(self, max_entries: int = 4096) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be positive")
        self._max_entries = max_entries
        self._values: dict[str, StressScenarioResult] = {}
        self._lock = asyncio.Lock()

    async def append(self, result: StressScenarioResult) -> bool:
        async with self._lock:
            existing = self._values.get(result.result_fingerprint)
            if existing is not None:
                return False
            if len(self._values) >= self._max_entries:
                raise RuntimeError("bounded stress audit capacity exhausted")
            self._values[result.result_fingerprint] = result
            return True

    async def history(self, *, limit: int = 1000) -> tuple[StressScenarioResult, ...]:
        values = sorted(
            self._values.values(), key=lambda item: (item.scenario_id, item.result_fingerprint)
        )
        return tuple(values[:limit])
