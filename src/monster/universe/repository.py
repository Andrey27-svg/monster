from __future__ import annotations

import asyncio
from typing import Protocol, TypeVar

from monster.universe.models import (
    Asset,
    AssetSymbolHistory,
    InstrumentLifecycleEvent,
    VenueInstrument,
)


class UniverseRepository(Protocol):
    async def save_asset(self, value: Asset) -> bool: ...
    async def save_instrument(self, value: VenueInstrument) -> bool: ...
    async def append_lifecycle(self, value: InstrumentLifecycleEvent) -> bool: ...
    async def append_symbol(self, value: AssetSymbolHistory) -> bool: ...
    async def list_assets(self) -> tuple[Asset, ...]: ...
    async def list_instruments(self) -> tuple[VenueInstrument, ...]: ...
    async def list_lifecycle(self, instrument_ids: tuple[str, ...]) -> tuple[InstrumentLifecycleEvent, ...]: ...
    async def list_symbols(self, asset_ids: tuple[str, ...]) -> tuple[AssetSymbolHistory, ...]: ...


T = TypeVar("T")


class InMemoryUniverseRepository:
    def __init__(self) -> None:
        self.assets: dict[str, Asset] = {}
        self.instruments: dict[str, VenueInstrument] = {}
        self.lifecycle: dict[str, InstrumentLifecycleEvent] = {}
        self.symbols: dict[str, AssetSymbolHistory] = {}
        self._lock = asyncio.Lock()

    @staticmethod
    def _put(values: dict[str, T], key: str, value: T, label: str) -> bool:
        existing = values.get(key)
        if existing is not None:
            if existing != value:
                raise ValueError(f"immutable {label} identity conflict")
            return False
        values[key] = value
        return True

    async def save_asset(self, value):
        async with self._lock:
            return self._put(self.assets, value.asset_id, value, "asset")

    async def save_instrument(self, value):
        async with self._lock:
            return self._put(self.instruments, value.instrument_id, value, "instrument")

    async def append_lifecycle(self, value):
        async with self._lock:
            return self._put(self.lifecycle, value.event_id, value, "lifecycle event")

    async def append_symbol(self, value):
        async with self._lock:
            return self._put(self.symbols, value.symbol_event_id, value, "symbol event")

    async def list_assets(self):
        return tuple(sorted(self.assets.values(), key=lambda item: item.asset_id))

    async def list_instruments(self):
        return tuple(sorted(self.instruments.values(), key=lambda item: item.instrument_id))

    async def list_lifecycle(self, instrument_ids):
        selected = set(instrument_ids)
        return tuple(sorted(
            (item for item in self.lifecycle.values() if item.instrument_id in selected),
            key=lambda item: (item.effective_at, item.observed_at, item.event_id),
        ))

    async def list_symbols(self, asset_ids):
        selected = set(asset_ids)
        return tuple(sorted(
            (item for item in self.symbols.values() if item.asset_id in selected),
            key=lambda item: (item.effective_from, item.observed_at, item.symbol_event_id),
        ))
