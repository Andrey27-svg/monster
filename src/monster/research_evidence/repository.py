from __future__ import annotations

from datetime import datetime
from typing import Protocol

from monster.market_context.models import AggregatedCandle, ContextTimeframe
from monster.research_evidence.models import (
    CollectorEvent, MarketResearchSnapshot, ResearchEvidenceSnapshot,
)


class ResearchEvidenceRepository(Protocol):
    async def save_market_snapshot(self, value: MarketResearchSnapshot) -> bool: ...
    async def save_symbol_snapshot(self, value: ResearchEvidenceSnapshot) -> bool: ...
    async def save_aggregate(self, value: AggregatedCandle) -> bool: ...
    async def append_event(self, value: CollectorEvent) -> bool: ...
    async def list_snapshots(self, *, start: datetime | None = None,
                             end: datetime | None = None) -> tuple[ResearchEvidenceSnapshot, ...]: ...
    async def list_events(self, *, start: datetime | None = None,
                          end: datetime | None = None) -> tuple[CollectorEvent, ...]: ...
    async def latest_aggregates(self, *, symbol: str, timeframe: ContextTimeframe,
                                limit: int = 60) -> tuple[AggregatedCandle, ...]: ...
    async def aggregate_records(self) -> tuple[AggregatedCandle, ...]: ...
    async def latest_market_snapshots(self, *, limit: int = 5) -> tuple[MarketResearchSnapshot, ...]: ...
    async def snapshot_summary(self) -> dict: ...


class InMemoryResearchEvidenceRepository:
    def __init__(self) -> None:
        self.markets: dict[str, MarketResearchSnapshot] = {}
        self.snapshots: dict[str, ResearchEvidenceSnapshot] = {}
        self.aggregates: dict[str, AggregatedCandle] = {}
        self.events: dict[str, CollectorEvent] = {}

    @staticmethod
    def _save(store: dict, key: str, value) -> bool:
        existing = store.get(key)
        if existing is not None and getattr(existing, "fingerprint", None) != getattr(value, "fingerprint", None):
            raise ValueError("immutable research evidence conflict")
        if existing is not None:
            return False
        store[key] = value
        return True

    async def save_market_snapshot(self, value):
        return self._save(self.markets, value.snapshot_id, value)

    async def save_symbol_snapshot(self, value):
        return self._save(self.snapshots, value.snapshot_id, value)

    async def save_aggregate(self, value):
        return self._save(self.aggregates, value.fingerprint, value)

    async def append_event(self, value):
        return self._save(self.events, value.event_id, value)

    async def list_snapshots(self, *, start=None, end=None):
        return tuple(sorted((value for value in self.snapshots.values()
            if (start is None or value.as_of >= start) and (end is None or value.as_of <= end)),
            key=lambda value: (value.as_of, value.symbol.value, value.snapshot_id)))

    async def list_events(self, *, start=None, end=None):
        return tuple(sorted((value for value in self.events.values()
            if (start is None or value.occurred_at >= start) and (end is None or value.occurred_at <= end)),
            key=lambda value: (value.occurred_at, value.event_id)))

    async def coverage_records(self, *, start=None, end=None):
        rows = await self.list_snapshots(start=start, end=end)
        return tuple({"symbol": item.symbol.value, "as_of": item.as_of,
            "state": item.state.value, "knowledge_mode": item.knowledge_mode.value,
            "coverage_flags": item.coverage_flags, "quality_flags": item.quality_flags,
            "provenance_breakdown": item.provenance_breakdown} for item in rows)

    async def latest_aggregates(self, *, symbol, timeframe, limit=60):
        values = [value for value in self.aggregates.values()
                  if value.symbol.value == symbol and value.timeframe is timeframe]
        return tuple(sorted(values, key=lambda value: value.open_time)[-limit:])

    async def aggregate_records(self):
        return tuple(sorted(self.aggregates.values(),
                            key=lambda value: (value.timeframe.value, value.symbol.value, value.open_time)))

    async def latest_market_snapshots(self, *, limit=5):
        values = sorted(self.markets.values(), key=lambda value: value.as_of)
        return tuple(values[-limit:])

    async def snapshot_summary(self):
        values = tuple(self.snapshots.values())
        identities = {(item.symbol.value, item.as_of) for item in values}
        return {
            "stored_symbol_snapshots": len(values),
            "latest_snapshot_at": max((item.as_of for item in values), default=None),
            "duplicate_symbol_as_of_groups": max(0, len(values) - len(identities)),
        }
