from __future__ import annotations

import argparse
import asyncio
import json
import time
from datetime import UTC, datetime, timedelta

from monster.common.config import get_settings
from monster.experiment.configuration import resource_policy_from_settings
from monster.experiment.resource import ResourceGovernor
from monster.market.models import Symbol
from monster.replay.models import PlaybackMode, ReplayConfig
from monster.replay.streaming import StreamingSQLHistoricalMarketDataSource
from monster.storage.candles import SQLAlchemyCandleRepository
from monster.storage.database import create_database_engine, create_session_factory


def _timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _symbol(value: str) -> Symbol:
    return Symbol(value.upper())


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Read-only bounded STREAMING_SQL source memory benchmark"
    )
    parser.add_argument("--symbols", nargs="+", type=_symbol, required=True)
    parser.add_argument("--end", type=_timestamp, required=True)
    parser.add_argument("--days", type=int, required=True)
    parser.add_argument("--prefetch-minutes", type=int, default=240)
    parser.add_argument("--sample-every-steps", type=int, default=60)
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    if args.days < 1 or args.days > 90:
        raise SystemExit("--days must be between 1 and 90")
    settings = get_settings()
    config = ReplayConfig(
        start_time=args.end - timedelta(days=args.days),
        end_time=args.end,
        symbols=tuple(args.symbols),
        playback_mode=PlaybackMode.FAST,
        warmup_candles=settings.replay_warmup_candles,
        starting_balance_rub=settings.paper_starting_balance_rub,
        rub_per_usdt=settings.paper_rub_per_usdt,
    )
    engine = create_database_engine(settings.database_url)
    governor = ResourceGovernor(resource_policy_from_settings(settings))
    source = StreamingSQLHistoricalMarketDataSource(
        SQLAlchemyCandleRepository(create_session_factory(engine)),
        chunk_minutes=args.prefetch_minutes,
    )
    started = time.perf_counter()
    try:
        dataset = await source.load(config)
        manifest_seconds = time.perf_counter() - started
        total_steps = int((config.end_time - config.start_time) / config.step)
        for step in range(total_steps + 1):
            await dataset.prepare(
                as_of=config.start_time + step * config.step,
                history_limit=config.warmup_candles,
            )
            if step % args.sample_every_steps == 0:
                governor.ensure_within_limits()
        observation = governor.observe()
        print(
            json.dumps(
                {
                    "mode": dataset.mode.value,
                    "symbols": [symbol.value for symbol in config.symbols],
                    "days": args.days,
                    "steps": total_steps,
                    "dataset_fingerprint": dataset.fingerprint,
                    "manifest_fingerprint": dataset.manifest.manifest_fingerprint,
                    "manifest_ready": all(
                        item.ready for item in dataset.manifest.symbols
                    ),
                    "manifest_candles": dataset.manifest.candle_count,
                    "manifest_seconds": manifest_seconds,
                    "runtime_seconds": time.perf_counter() - started,
                    "resource": observation.model_dump(mode="json"),
                    "source_telemetry": dataset.telemetry.model_dump(mode="json"),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
