from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any, Protocol

from monster.runtime.models import ProvenanceRange, RuntimeState, SourceCursor


class RuntimeRepository(Protocol):
    async def latest_session(self) -> dict[str, Any] | None: ...
    async def latest_live_session(self) -> dict[str, Any] | None: ...
    async def create_session(self, values: dict[str, Any]) -> None: ...
    async def update_session(self, session_id: str, values: dict[str, Any]) -> None: ...
    async def append_transition(
        self, session_id: str, state: RuntimeState, *, occurred_at: datetime, detail: dict[str, Any]
    ) -> None: ...
    async def append_recovery_event(self, values: dict[str, Any]) -> bool: ...
    async def list_recovery_events(self, session_id: str | None = None) -> list[dict[str, Any]]: ...
    async def upsert_cursor(self, cursor: SourceCursor) -> None: ...
    async def get_cursor(
        self, venue: str, symbol: str, timeframe: str, source: str
    ) -> SourceCursor | None: ...
    async def append_provenance(self, value: ProvenanceRange) -> bool: ...


class InMemoryRuntimeRepository:
    def __init__(self) -> None:
        self.sessions: dict[str, dict[str, Any]] = {}
        self.transitions: list[dict[str, Any]] = []
        self.recovery_events: dict[str, dict[str, Any]] = {}
        self.cursors: dict[tuple[str, str, str, str], SourceCursor] = {}
        self.provenance: dict[str, ProvenanceRange] = {}
        self._lock = asyncio.Lock()

    async def latest_session(self) -> dict[str, Any] | None:
        if not self.sessions:
            return None
        return max(self.sessions.values(), key=lambda item: item["started_at"]).copy()

    async def latest_live_session(self) -> dict[str, Any] | None:
        live_ids = {
            item["session_id"]
            for item in self.transitions
            if item["state"] == RuntimeState.LIVE.value
        }
        values = [item for key, item in self.sessions.items() if key in live_ids]
        if not values:
            return None
        return max(values, key=lambda item: item["started_at"]).copy()

    async def create_session(self, values: dict[str, Any]) -> None:
        async with self._lock:
            session_id = str(values["session_id"])
            if session_id in self.sessions:
                raise ValueError("runtime session already exists")
            self.sessions[session_id] = dict(values)

    async def update_session(self, session_id: str, values: dict[str, Any]) -> None:
        async with self._lock:
            row = self.sessions[session_id]
            if row.get("ended_at") is not None:
                raise ValueError("closed runtime session is immutable")
            row.update(values)

    async def append_transition(
        self, session_id: str, state: RuntimeState, *, occurred_at: datetime, detail: dict[str, Any]
    ) -> None:
        self.transitions.append(
            {"session_id": session_id, "state": state.value, "occurred_at": occurred_at, "detail": detail}
        )

    async def append_recovery_event(self, values: dict[str, Any]) -> bool:
        key = str(values["event_key"])
        async with self._lock:
            if key in self.recovery_events:
                return False
            self.recovery_events[key] = dict(values)
            return True

    async def list_recovery_events(self, session_id: str | None = None) -> list[dict[str, Any]]:
        values = list(self.recovery_events.values())
        if session_id is not None:
            values = [item for item in values if item["session_id"] == session_id]
        return sorted(values, key=lambda item: item["created_at"])

    async def upsert_cursor(self, cursor: SourceCursor) -> None:
        self.cursors[(cursor.venue, cursor.symbol, cursor.timeframe, cursor.source)] = cursor

    async def get_cursor(
        self, venue: str, symbol: str, timeframe: str, source: str
    ) -> SourceCursor | None:
        return self.cursors.get((venue, symbol, timeframe, source))

    async def append_provenance(self, value: ProvenanceRange) -> bool:
        key = value.source_fingerprint
        if key in self.provenance:
            return False
        self.provenance[key] = value
        return True
