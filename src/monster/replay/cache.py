from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass

from monster.replay.models import ReplayStep


@dataclass(frozen=True)
class ReplayCacheStats:
    hits: int
    misses: int
    evictions: int
    current_entries: int
    peak_entries: int
    estimated_memory_bytes: int
    feature_calculations: int
    scanner_calculations: int

    @property
    def hit_ratio(self) -> float:
        total = self.hits + self.misses
        return self.hits / total if total else 0.0


class ReplaySnapshotCache:
    """Bounded LRU of immutable market-derived replay steps."""

    def __init__(self, *, max_entries: int = 4096, enabled: bool = True) -> None:
        if max_entries < 1:
            raise ValueError("cache max_entries must be positive")
        self.max_entries = max_entries
        self.enabled = enabled
        self._items: OrderedDict[tuple[object, ...], tuple[ReplayStep, int]] = (
            OrderedDict()
        )
        self._hits = 0
        self._misses = 0
        self._evictions = 0
        self._peak_entries = 0
        self._estimated_bytes = 0
        self._feature_calculations = 0
        self._scanner_calculations = 0

    def get(self, key: tuple[object, ...]) -> ReplayStep | None:
        if not self.enabled:
            self._misses += 1
            return None
        item = self._items.get(key)
        if item is None:
            self._misses += 1
            return None
        self._items.move_to_end(key)
        self._hits += 1
        return item[0]

    def put(self, key: tuple[object, ...], step: ReplayStep) -> None:
        if not self.enabled:
            return
        size = len(step.model_dump_json().encode("utf-8"))
        existing = self._items.pop(key, None)
        if existing is not None:
            self._estimated_bytes -= existing[1]
        self._items[key] = (step, size)
        self._estimated_bytes += size
        while len(self._items) > self.max_entries:
            _, (_, removed_size) = self._items.popitem(last=False)
            self._estimated_bytes -= removed_size
            self._evictions += 1
        self._peak_entries = max(self._peak_entries, len(self._items))

    def record_calculations(self, *, features: int, scanner: int) -> None:
        self._feature_calculations += features
        self._scanner_calculations += scanner

    def clear(self) -> None:
        self._items.clear()
        self._estimated_bytes = 0

    @property
    def stats(self) -> ReplayCacheStats:
        return ReplayCacheStats(
            hits=self._hits,
            misses=self._misses,
            evictions=self._evictions,
            current_entries=len(self._items),
            peak_entries=self._peak_entries,
            estimated_memory_bytes=self._estimated_bytes,
            feature_calculations=self._feature_calculations,
            scanner_calculations=self._scanner_calculations,
        )
