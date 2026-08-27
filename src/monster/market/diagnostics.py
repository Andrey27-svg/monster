from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

from monster.market.models import MarketUpdate, Symbol


@dataclass
class TradeDiagnostics:
    """Per-process diagnostics; records events but never filters them."""

    total_trade_events: int = 0
    unique_trade_ids: int = 0
    duplicate_trade_ids: int = 0
    seen_window_capacity: int = 250_000
    _seen: set[tuple[Symbol, int]] = field(default_factory=set, repr=False)
    _order: deque[tuple[Symbol, int]] = field(default_factory=deque, repr=False)

    def record(self, update: MarketUpdate) -> bool:
        self.total_trade_events += 1
        identity = (update.symbol, update.trade_id)
        if identity in self._seen:
            self.duplicate_trade_ids += 1
            return True
        self._seen.add(identity)
        self._order.append(identity)
        if len(self._order) > self.seen_window_capacity:
            self._seen.discard(self._order.popleft())
        self.unique_trade_ids += 1
        return False

    def snapshot(self) -> dict[str, Any]:
        return {
            "total_trade_events": self.total_trade_events,
            "unique_trade_ids": self.unique_trade_ids,
            "duplicate_trade_ids": self.duplicate_trade_ids,
        }
