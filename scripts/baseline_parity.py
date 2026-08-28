from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from monster.research_parity.verify import ParityMismatch, capture_to, verify_golden


DEFAULT_GOLDEN = Path("tests/fixtures/baseline_parity/baseline-v1.json")


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description="Offline baseline-v1 parity harness")
    commands = value.add_subparsers(dest="command", required=True)
    verify = commands.add_parser("verify", help="fail closed against committed golden")
    verify.add_argument("--golden", type=Path, default=DEFAULT_GOLDEN)
    capture = commands.add_parser("capture", help="capture to a new, explicitly named file")
    capture.add_argument("--output", type=Path, required=True)
    return value


async def run(args: argparse.Namespace) -> int:
    if args.command == "verify":
        try:
            artifact = await verify_golden(args.golden)
        except ParityMismatch as exc:
            print(f"FAIL: {exc}")
            return 1
        print(f"PASS baseline-v1 semantic_trace={artifact.manifest.semantic_trace_fingerprint}")
        return 0
    artifact = await capture_to(args.output)
    print(f"CAPTURED {args.output} semantic_trace={artifact.manifest.semantic_trace_fingerprint}")
    print("Review as a financial semantic change; capture never updates the committed golden.")
    return 0


def main() -> int:
    return asyncio.run(run(parser().parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
