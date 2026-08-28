from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime
from pathlib import Path

from monster.challenge_tape.builder import ChallengeTapeBuilder, TapeBuildSpec
from monster.challenge_tape.reader import ChallengeTapeReader
from monster.challenge_tape.verify import ChallengeTapeVerificationError, verify_tape
from monster.decision.policy import BaselineDecisionPolicy
from monster.features.calculator import FeatureCalculator
from monster.market.models import Candle, Symbol
from monster.replay.models import ReplayConfig
from monster.replay.source import InMemoryHistoricalMarketDataSource
from monster.scanner.scoring import OpportunityScorer
from monster.scanner.service import ScannerService


def cli() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build or verify an offline Challenge Tape")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    build.add_argument("--candles", type=Path, required=True, help="canonical Candle JSONL input")
    build.add_argument("--output", type=Path, required=True)
    build.add_argument("--start", type=datetime.fromisoformat, required=True)
    build.add_argument("--end", type=datetime.fromisoformat, required=True)
    build.add_argument("--symbols", nargs="+", choices=[item.value for item in Symbol], required=True)
    verify = commands.add_parser("verify")
    verify.add_argument("path", type=Path)
    return parser


async def build(args) -> int:
    symbols = tuple(Symbol(item) for item in args.symbols)
    values = {symbol: [] for symbol in symbols}
    with args.candles.open("r", encoding="utf-8") as stream:
        for line in stream:
            candle = Candle.model_validate(json.loads(line))
            if candle.symbol in values:
                values[candle.symbol].append(candle)
    warmup = FeatureCalculator.REQUIRED_CANDLES
    config = ReplayConfig(
        start_time=args.start, end_time=args.end, symbols=symbols,
        warmup_candles=warmup, source="challenge-tape-jsonl-v1",
    )
    dataset = await InMemoryHistoricalMarketDataSource(values).load(config)
    builder = ChallengeTapeBuilder(
        dataset=dataset, calculator=FeatureCalculator(),
        scanner=ScannerService(OpportunityScorer()), policy=BaselineDecisionPolicy(),
    )
    manifest = await builder.build(
        TapeBuildSpec(start_time=args.start, end_time=args.end, symbols=symbols), args.output
    )
    print(f"BUILT rows={manifest.row_count} fingerprint={manifest.tape_content_fingerprint}")
    return 0


def main() -> int:
    args = cli().parse_args()
    if args.command == "build":
        return asyncio.run(build(args))
    try:
        manifest = verify_tape(args.path)
        summary = ChallengeTapeReader(args.path).summary()
    except ChallengeTapeVerificationError as exc:
        print(f"FAIL: {exc}")
        return 1
    print(f"PASS rows={summary.total_rows} fingerprint={manifest.tape_content_fingerprint}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
