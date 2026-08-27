"""Short real public-data/runtime smoke; no trading actions."""

from __future__ import annotations

import argparse
import json
import time

from fastapi.testclient import TestClient

from monster.api.app import create_app
from monster.common.config import Settings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hold-seconds", type=float, default=8)
    parser.add_argument("--ready-timeout", type=float, default=45)
    args = parser.parse_args()
    app = create_app(Settings())
    started = time.monotonic()
    with TestClient(app) as client:
        deadline = time.monotonic() + args.ready_timeout
        ready = {}
        status = client.get("/runtime/status").json()
        while time.monotonic() < deadline:
            ready = client.get("/ready").json()
            status = client.get("/runtime/status").json()
            if status["runtime_state"] == "LIVE" and ready.get("ready"):
                break
            time.sleep(1)
        time.sleep(max(0, args.hold_seconds))
        ready = client.get("/ready").json()
        status = client.get("/runtime/status").json()
        recovery = client.get("/runtime/recovery").json()
        features = client.get("/market/features").json()
        output = {
            "runtime": status,
            "ready": ready,
            "recovery": recovery,
            "feature_symbols": [item["symbol"] for item in features],
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 0 if status["runtime_state"] == "LIVE" and ready.get("ready") else 1


if __name__ == "__main__":
    raise SystemExit(main())
