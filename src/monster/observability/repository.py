from __future__ import annotations

from datetime import datetime
from typing import Protocol

from monster.observability.models import FunnelDecisionEvent


class FunnelEventRepository(Protocol):
    """A read-only bounded view over existing immutable decision audit rows."""

    async def list_events(
        self,
        account_id: str,
        *,
        start_at: datetime,
        end_at: datetime,
    ) -> tuple[FunnelDecisionEvent, ...]: ...


class InMemoryFunnelEventRepository:
    def __init__(self, events: tuple[FunnelDecisionEvent, ...] = ()) -> None:
        self.events = events
        self.fail = False

    async def list_events(
        self,
        account_id: str,
        *,
        start_at: datetime,
        end_at: datetime,
    ) -> tuple[FunnelDecisionEvent, ...]:
        if self.fail:
            raise RuntimeError("diagnostics recorder unavailable")
        return tuple(
            item for item in self.events if start_at <= item.timestamp <= end_at
        )
