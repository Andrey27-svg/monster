from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

from monster.api.app import create_app
from monster.runtime.market import _rss_bytes


async def run(output: Path, timeout_seconds: int) -> dict[str, object]:
    app = create_app()
    started = time.perf_counter()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://monster") as client:
            deadline = time.monotonic() + timeout_seconds
            readiness = None
            intelligence = None
            while time.monotonic() < deadline:
                readiness = (await client.get("/ready")).json()
                intelligence = (await client.get("/intelligence/status")).json()
                if readiness.get("ready") and intelligence.get("healthy_sources"):
                    break
                await asyncio.sleep(1)
            runtime = (await client.get("/runtime/status")).json()
            sources = (await client.get("/intelligence/sources")).json()
    result = {
        "completed_at": datetime.now(UTC).isoformat(),
        "runtime_seconds": time.perf_counter() - started,
        "peak_rss_bytes": _rss_bytes(),
        "ready": readiness,
        "intelligence": intelligence,
        "runtime": runtime,
        "sources": sources,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


if __name__ == "__main__":
    result = asyncio.run(run(Path("artifacts/phase8_0_app_smoke.json"), 90))
    print(json.dumps(result, ensure_ascii=False, indent=2))
