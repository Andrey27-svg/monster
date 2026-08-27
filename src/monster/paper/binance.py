from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

import httpx

from monster.market.models import Symbol
from monster.paper.errors import PaperValidationError
from monster.paper.orderbook import OrderBookLevel, OrderBookSnapshot


class BinanceOrderBookProvider:
    """Public market-data-only REST depth adapter; it cannot submit orders."""

    def __init__(self, rest_url: str, *, depth_limit: int = 100) -> None:
        self._rest_url = rest_url.rstrip("/")
        self._depth_limit = depth_limit

    async def get_order_book(self, symbol: Symbol) -> OrderBookSnapshot:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(
                    f"{self._rest_url}/api/v3/depth",
                    params={
                        "symbol": symbol.value.replace("/", ""),
                        "limit": self._depth_limit,
                    },
                )
                response.raise_for_status()
                payload = response.json()
            return OrderBookSnapshot(
                symbol=symbol,
                timestamp=datetime.now(UTC),
                bids=self._levels(payload.get("bids")),
                asks=self._levels(payload.get("asks")),
                source="binance_rest_depth",
                last_update_id=int(payload["lastUpdateId"]),
            )
        except (httpx.HTTPError, KeyError, TypeError, ValueError, InvalidOperation) as exc:
            raise PaperValidationError("Binance public depth snapshot unavailable") from exc

    @staticmethod
    def _levels(raw: object) -> tuple[OrderBookLevel, ...]:
        if not isinstance(raw, list):
            raise ValueError("depth levels must be a list")
        return tuple(
            OrderBookLevel(price=Decimal(item[0]), quantity=Decimal(item[1]))
            for item in raw
        )
