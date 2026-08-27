from __future__ import annotations

import asyncio
import ctypes
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

from monster.api.app import create_app


EXPERIMENT_ID = "865af814-d8c4-5024-8758-fc0c76d6b689"


def peak_rss_bytes() -> int:
    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
        ]
    value = Counters()
    value.cb = ctypes.sizeof(value)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(Counters), ctypes.c_ulong]
    if not psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(value), value.cb):
        return 0
    return int(value.PeakWorkingSetSize)


async def pass_once(seconds: int) -> dict:
    app = create_app()
    started = time.perf_counter()
    cpu_started = time.process_time()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://monster") as client:
            deadline = time.monotonic() + seconds
            readiness = None
            while time.monotonic() < deadline:
                readiness = (await client.get("/ready")).json()
                if readiness.get("ready"):
                    # Keep a bounded observation window after readiness.
                    await asyncio.sleep(min(15, max(0, deadline - time.monotonic())))
                    break
                await asyncio.sleep(1)
            runtime = (await client.get("/runtime/status")).json()
            forward = (await client.get("/forward/status", params={"experiment_id": EXPERIMENT_ID})).json()
            market = (await client.get("/market/status")).json()
            intelligence = (await client.get("/intelligence/status")).json()
    wall = time.perf_counter() - started
    cpu = time.process_time() - cpu_started
    return {
        "wall_seconds": wall,
        "cpu_seconds": cpu,
        "average_one_core_cpu_percent": cpu / wall * 100 if wall else 0,
        "peak_rss_bytes": peak_rss_bytes(),
        "ready": readiness,
        "runtime": runtime,
        "forward": forward,
        "market": market,
        "intelligence": intelligence,
    }


async def main() -> None:
    passes = [await pass_once(30)]
    runtime_state = passes[-1]["runtime"].get("runtime_state", passes[-1]["runtime"].get("state"))
    if runtime_state == "RECOVERY_REQUIRED" or not passes[-1]["ready"].get("ready"):
        passes.append(await pass_once(75))
    payload = {
        "completed_at": datetime.now(UTC).isoformat(),
        "experiment_id": EXPERIMENT_ID,
        "bounded": True,
        "placed_or_closed_orders": False,
        "passes": passes,
    }
    output = Path("artifacts/phase8_6_forward_live_smoke.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
