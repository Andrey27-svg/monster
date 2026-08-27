from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime, timedelta

from monster.common.config import get_settings
from monster.common.logging import configure_logging
from monster.market.bybit import BybitMarketDataProvider
from monster.market.models import Symbol
from monster.market.provider import LegacyMarketDataProviderAdapter
from monster.replay.source import HistoricalCandleImporter
from monster.storage.candles import SQLAlchemyCandleRepository
from monster.storage.database import create_database_engine, create_session_factory


def _timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _symbol(value: str) -> Symbol:
    return Symbol(value.upper())


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Explicit Bybit Spot 1m history import")
    parser.add_argument("--symbols", nargs="+", required=True, type=_symbol)
    parser.add_argument("--start", required=True, type=_timestamp)
    parser.add_argument("--end", required=True, type=_timestamp)
    parser.add_argument("--page-limit", type=int, default=1000)
    parser.add_argument("--request-delay", type=float, default=0.2)
    parser.add_argument("--resume", action=argparse.BooleanOptionalAction, default=True)
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    if args.end - args.start > timedelta(days=92):
        raise SystemExit("Import range is limited to 92 days per explicit command")
    settings = get_settings()
    configure_logging(settings.log_level)
    engine = create_database_engine(settings.database_url)
    try:
        repository = SQLAlchemyCandleRepository(create_session_factory(engine))
        provider = LegacyMarketDataProviderAdapter(
            BybitMarketDataProvider(
                settings.bybit_market_data_ws_url,
                settings.bybit_market_data_rest_url,
                max_retries=settings.bybit_rest_max_retries,
                retry_initial_seconds=settings.bybit_rest_retry_initial_seconds,
                orderbook_depth=settings.multi_exchange_orderbook_depth,
            )
        )
        importer = HistoricalCandleImporter(
            provider,
            repository,
            source="bybit_rest_history",
            page_limit=args.page_limit,
            request_delay_seconds=args.request_delay,
        )
        counts = await importer.import_range(
            args.symbols,
            start_time=args.start,
            end_time=args.end,
            resume=args.resume,
            progress_callback=lambda progress: print(
                json.dumps(progress.model_dump(mode="json"), ensure_ascii=False),
                file=sys.stderr,
            ),
        )
        print(json.dumps({symbol.value: count for symbol, count in counts.items()}))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
