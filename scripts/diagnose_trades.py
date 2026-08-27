from __future__ import annotations

import argparse
import asyncio
import json
from collections import defaultdict
from typing import Any

from monster.common.config import get_settings
from monster.market.binance import BinanceMarketDataProvider
from monster.market.diagnostics import TradeDiagnostics
from monster.market.models import MarketUpdate, Symbol


async def diagnose(seconds: float) -> dict[str, Any]:
    settings = get_settings()
    symbols = settings.market_symbols
    provider = BinanceMarketDataProvider(
        settings.market_data_ws_url,
        settings.market_data_rest_url,
        reconnect_initial_seconds=settings.market_data_reconnect_initial_seconds,
        reconnect_max_seconds=settings.market_data_reconnect_max_seconds,
    )
    diagnostics = TradeDiagnostics()
    value_groups: dict[tuple[str, str, str, str], list[int]] = defaultdict(list)
    try:
        async with asyncio.timeout(seconds):
            async for event in provider.stream(symbols):
                if isinstance(event, MarketUpdate):
                    diagnostics.record(event)
                    signature = (
                        event.symbol.value,
                        str(event.price),
                        str(event.quantity),
                        event.event_time.isoformat(),
                    )
                    value_groups[signature].append(event.trade_id)
    except TimeoutError:
        pass
    repeated_groups = sorted(
        (
            {
                "symbol": signature[0],
                "price": signature[1],
                "quantity": signature[2],
                "event_time": signature[3],
                "group_size": len(trade_ids),
                "sample_trade_ids": trade_ids[:10],
            }
            for signature, trade_ids in value_groups.items()
            if len(trade_ids) > 1
        ),
        key=lambda group: group["group_size"],
        reverse=True,
    )
    return {
        "seconds": seconds,
        **diagnostics.snapshot(),
        "identical_value_groups": len(repeated_groups),
        "identical_value_events": sum(group["group_size"] for group in repeated_groups),
        "largest_identical_group": (
            repeated_groups[0]["group_size"] if repeated_groups else 0
        ),
        "sample_identical_groups": repeated_groups[:3],
        "reconnect_count": provider.reconnect_count,
        "provider_errors": provider.error_count,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Diagnose duplicate Binance trade IDs")
    parser.add_argument("--seconds", type=float, default=30)
    return parser.parse_args()


if __name__ == "__main__":
    arguments = parse_args()
    if arguments.seconds <= 0:
        raise SystemExit("--seconds must be greater than zero")
    print(json.dumps(asyncio.run(diagnose(arguments.seconds)), indent=2))
