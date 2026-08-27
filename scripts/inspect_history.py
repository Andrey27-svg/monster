from __future__ import annotations

import argparse
import asyncio
import json

from sqlalchemy import func, select, text

from monster.common.config import get_settings
from monster.storage.database import create_database_engine, create_session_factory
from monster.storage.models import OHLCVCandle


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Read-only normalized historical-candle coverage and storage report"
    )
    parser.add_argument("--source", default="binance_rest_history")
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    sessions = create_session_factory(engine)
    try:
        async with sessions() as session:
            rows = (
                await session.execute(
                    select(
                        OHLCVCandle.symbol,
                        func.count().label("candle_count"),
                        func.min(OHLCVCandle.open_time).label("first_open_time"),
                        func.max(OHLCVCandle.open_time).label("last_open_time"),
                    )
                    .where(OHLCVCandle.source == args.source)
                    .group_by(OHLCVCandle.symbol)
                    .order_by(OHLCVCandle.symbol)
                )
            ).all()
            payload = {
                "source": args.source,
                "symbols": [
                    {
                        "symbol": row.symbol,
                        "candle_count": row.candle_count,
                        "first_open_time": row.first_open_time.isoformat(),
                        "last_open_time": row.last_open_time.isoformat(),
                    }
                    for row in rows
                ],
            }
            if engine.dialect.name == "postgresql":
                table_names = (
                    "ohlcv_candles",
                    "decision_audits",
                    "paper_transactions",
                    "experiments",
                    "experiment_run_progress",
                )
                payload["storage_bytes"] = {
                    table_name: int(
                        await session.scalar(
                            text("SELECT pg_total_relation_size(:table_name)"),
                            {"table_name": table_name},
                        )
                        or 0
                    )
                    for table_name in table_names
                }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
