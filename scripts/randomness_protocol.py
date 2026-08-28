from __future__ import annotations

import argparse
from pathlib import Path

from monster.randomness_protocol.verify import (
    ProtocolVerificationError, capture_default, verify_protocol,
)


DEFAULT_PROTOCOL = Path("research/protocols/randomness-challenge-v1.json")


def main() -> int:
    parser = argparse.ArgumentParser(description="Capture or verify Randomness Challenge Protocol v1")
    commands = parser.add_subparsers(dest="command", required=True)
    verify = commands.add_parser("verify")
    verify.add_argument("--path", type=Path, default=DEFAULT_PROTOCOL)
    capture = commands.add_parser("capture")
    capture.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "capture":
        artifact = capture_default(args.output)
        print(f"CAPTURED {args.output} fingerprint={artifact.protocol_fingerprint}")
        return 0
    try:
        artifact = verify_protocol(args.path)
    except ProtocolVerificationError as exc:
        print(f"FAIL: {exc}")
        return 1
    print(f"PASS protocol={artifact.protocol.protocol_version} fingerprint={artifact.protocol_fingerprint}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
