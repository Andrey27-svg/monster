from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

import httpx

from monster.api.app import create_app
from monster.common.config import get_settings


async def main() -> None:
    parser = argparse.ArgumentParser(description="Bounded live Phase 7.0 shadow smoke")
    parser.add_argument("--seconds", type=int, default=75)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not 10 <= args.seconds <= 300:
        raise ValueError("smoke duration must be between 10 and 300 seconds")
    app = create_app(get_settings())
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        await asyncio.sleep(args.seconds)
        async with httpx.AsyncClient(transport=transport, base_url="http://local") as client:
            responses = {
                "ready": (await client.get("/ready")).json(),
                "regime": (await client.get("/market/regime")).json(),
                "shock": (await client.get("/risk/systemic-shock")).json(),
                "multi_exchange": (
                    await client.get("/market/multi-exchange/status")
                ).json(),
            }
    serialized = json.dumps(responses, ensure_ascii=False, indent=2, default=str)
    if args.output:
        args.output.write_text(serialized + "\n", encoding="utf-8")
    print(serialized)


if __name__ == "__main__":
    asyncio.run(main())
