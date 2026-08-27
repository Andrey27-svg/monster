from __future__ import annotations

import argparse
import asyncio
import json

import httpx

from monster.api.app import create_app
from monster.common.config import get_settings


async def run(seconds: float) -> dict[str, object]:
    base = get_settings()
    settings = base.model_copy(
        update={
            "log_level": "ERROR",
            "multi_exchange_snapshot_interval_seconds": 5.0,
            "multi_exchange_binance_orderbook_interval_seconds": 5.0,
            "market_data_backfill_limit": 61,
        }
    )
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        await asyncio.sleep(seconds)
        async with httpx.AsyncClient(transport=transport, base_url="http://smoke") as client:
            ready = (await client.get("/ready")).json()
            status = (await client.get("/market/multi-exchange/status")).json()
            snapshots = (await client.get("/market/cross-exchange")).json()
            features = (await client.get("/market/features")).json()
    compact_snapshots = {
        item["symbol"]: {
            "as_of": item["as_of"],
            "binance_price": item["venues"]["BINANCE"]["price"],
            "bybit_price": item["venues"]["BYBIT"]["price"],
            "divergence_bps": item["price_divergence_bps"],
            "spread_difference_bps": item["spread_difference_bps"],
            "liquidity_ratio": item["liquidity_ratio"],
            "consensus_state": item["consensus_state"],
            "anomaly_state": item["anomaly_state"],
        }
        for item in snapshots
    }
    return {
        "seconds": seconds,
        "ready": {
            "ready": ready["ready"],
            "status": ready["status"],
            "reasons": ready["reasons"],
            "warnings": ready["warnings"],
            "checks": ready["checks"],
        },
        "multi_exchange_status": {
            "enabled": status["enabled"],
            "shadow_mode": status["shadow_mode"],
            "affects_readiness": status["affects_readiness"],
            "duplicate_trade_ids": status["duplicate_trade_ids"],
            "event_counters": status["event_counters"],
            "venues": status["venues"],
            "research": status["research"],
        },
        "snapshot_count": len(snapshots),
        "snapshots": compact_snapshots,
        "feature_quality": {
            item["symbol"]: item["data_quality"] for item in features
        },
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Bounded Binance+Bybit Phase 6.75 smoke")
    parser.add_argument("--seconds", type=float, default=25.0)
    return parser.parse_args()


if __name__ == "__main__":
    arguments = parse_args()
    if arguments.seconds <= 0 or arguments.seconds > 120:
        raise SystemExit("--seconds must be in (0, 120]")
    print(json.dumps(asyncio.run(run(arguments.seconds)), ensure_ascii=False, indent=2))
