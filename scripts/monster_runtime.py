"""Human-readable local runtime status CLI (read-only)."""

from __future__ import annotations

import argparse
import json
import sys
from urllib.error import URLError
from urllib.request import urlopen


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("status", "recovery", "inspect"))
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    path = "/runtime/recovery" if args.command == "recovery" else "/runtime/status"
    try:
        with urlopen(args.url.rstrip("/") + path, timeout=5) as response:
            data = json.load(response)
    except (URLError, TimeoutError, json.JSONDecodeError) as exc:
        print(f"Monster недоступен: {exc}", file=sys.stderr)
        return 1
    if args.command == "inspect":
        print("Startup inspection (read-only)")
        print(f"  state: {data['runtime_state']}")
        print(f"  reconciliation: {data['reconciliation_status']}")
        print(f"  gaps: {json.dumps(data['market_gap_summary'], ensure_ascii=False)}")
        print(f"  backfill: {json.dumps(data['backfill_progress'], ensure_ascii=False)}")
        print(f"  new risk allowed: {data['new_risk_allowed']}")
    else:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
