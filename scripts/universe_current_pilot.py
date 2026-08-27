"""Bounded read-only Phase 9.1 current metadata pilot; never writes storage."""

from __future__ import annotations

import asyncio
import json

from monster.universe.provider import BinanceSpotUniverseProvider, BybitSpotUniverseProvider


async def main() -> None:
    snapshots = await asyncio.gather(
        BinanceSpotUniverseProvider().fetch_current(),
        BybitSpotUniverseProvider().fetch_current(),
    )
    output = []
    for snapshot in snapshots:
        representatives = [
            item.model_dump(mode="json")
            for item in snapshot.instruments
            if item.base_asset in {"BTC", "ETH", "SOL"} and item.quote_asset == "USDT"
        ]
        output.append({
            "provider": snapshot.provider,
            "venue": snapshot.venue.value,
            "coverage": snapshot.coverage.value,
            "request_count": snapshot.request_count,
            "instrument_count": len(snapshot.instruments),
            "representatives": representatives,
            "warnings": snapshot.warnings,
        })
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
