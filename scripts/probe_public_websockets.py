"""Short read-only Binance/Bybit public WebSocket transport probe."""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, datetime
from urllib.parse import urlsplit

from websockets.asyncio.client import connect

from monster.common.config import get_settings
from monster.market.binance import BinanceMarketDataProvider
from monster.market.bybit import BybitMarketDataProvider


def _endpoint(value: str) -> dict[str, object]:
    parsed = urlsplit(value)
    return {
        "host": parsed.hostname,
        "port": parsed.port or (443 if parsed.scheme == "wss" else 80),
        "path": parsed.path,
        "ssl": parsed.scheme == "wss",
    }


async def _binance(*, bypass_proxy: bool, timeout: float) -> dict[str, object]:
    settings = get_settings()
    provider = BinanceMarketDataProvider(settings.market_data_ws_url)
    url = provider._stream_url(settings.market_symbols)
    kwargs: dict[str, object] = {"ping_interval": 20, "ping_timeout": 60}
    if bypass_proxy:
        kwargs["proxy"] = None
    started = datetime.now(UTC)
    async with asyncio.timeout(timeout):
        async with connect(url, **kwargs) as websocket:
            raw = await websocket.recv()
    message = json.loads(raw)
    return {
        "provider": "binance",
        "ok": True,
        "proxy_mode": "bypass" if bypass_proxy else "environment_default",
        "endpoint": _endpoint(url),
        "combined_stream": True,
        "symbol_count": len(settings.market_symbols),
        "first_event_type": message.get("data", {}).get("e"),
        "elapsed_seconds": (datetime.now(UTC) - started).total_seconds(),
    }


async def _bybit(*, bypass_proxy: bool, timeout: float) -> dict[str, object]:
    settings = get_settings()
    provider = BybitMarketDataProvider(
        settings.bybit_market_data_ws_url,
        orderbook_depth=settings.multi_exchange_orderbook_depth,
    )
    topics = [
        topic
        for symbol in settings.market_symbols
        for topic in provider._topics(symbol)
    ]
    kwargs: dict[str, object] = {"ping_interval": None}
    if bypass_proxy:
        kwargs["proxy"] = None
    started = datetime.now(UTC)
    received = 0
    data_topic = None
    async with asyncio.timeout(timeout):
        async with connect(settings.bybit_market_data_ws_url, **kwargs) as websocket:
            for index in range(0, len(topics), 10):
                await websocket.send(
                    json.dumps(
                        {
                            "op": "subscribe",
                            "req_id": f"monster-probe-{index // 10}",
                            "args": topics[index : index + 10],
                        }
                    )
                )
            async for raw in websocket:
                received += 1
                message = json.loads(raw)
                if isinstance(message.get("topic"), str):
                    data_topic = message["topic"]
                    break
    return {
        "provider": "bybit",
        "ok": data_topic is not None,
        "proxy_mode": "bypass" if bypass_proxy else "environment_default",
        "endpoint": _endpoint(settings.bybit_market_data_ws_url),
        "subscription_topics": len(topics),
        "raw_messages_until_data": received,
        "first_data_topic": data_topic,
        "elapsed_seconds": (datetime.now(UTC) - started).total_seconds(),
    }


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--proxy-mode", choices=("default", "bypass"), default="default")
    parser.add_argument("--provider", choices=("all", "binance", "bybit"), default="all")
    parser.add_argument("--timeout", type=float, default=15.0)
    args = parser.parse_args()
    bypass = args.proxy_mode == "bypass"
    results: list[dict[str, object]] = []
    probes = {
        "binance": _binance,
        "bybit": _bybit,
    }
    selected = probes.values() if args.provider == "all" else (probes[args.provider],)
    for probe in selected:
        try:
            results.append(await probe(bypass_proxy=bypass, timeout=args.timeout))
        except Exception as exc:  # Exact diagnostic output is the purpose of this tool.
            results.append(
                {
                    "provider": probe.__name__.removeprefix("_"),
                    "ok": False,
                    "proxy_mode": args.proxy_mode,
                    "exception_type": type(exc).__name__,
                    "message": " ".join(str(exc).split())[:500],
                }
            )
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return int(not all(bool(item["ok"]) for item in results))


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
