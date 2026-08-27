from __future__ import annotations

import asyncio
import json

from sqlalchemy import text

from monster.common.config import get_settings
from monster.storage.database import create_database_engine


TABLES = (
    "ohlcv_candles",
    "decision_audits",
    "decision_theses",
    "paper_transactions",
    "experiment_runs",
    "experiment_metrics",
    "experiment_run_progress",
    "experiment_integrity_events",
)


async def main() -> None:
    engine = create_database_engine(get_settings().database_url)
    try:
        async with engine.connect() as connection:
            dialect = connection.dialect.name
            candles = (
                await connection.execute(
                    text(
                        """
                        SELECT symbol, source, COUNT(*) AS rows,
                               MIN(open_time) AS first_open_time,
                               MAX(open_time) AS last_open_time
                        FROM ohlcv_candles
                        GROUP BY symbol, source
                        ORDER BY symbol, source
                        """
                    )
                )
            ).mappings().all()
            table_stats = []
            for table in TABLES:
                count = (
                    await connection.execute(text(f"SELECT COUNT(*) FROM {table}"))
                ).scalar_one()
                physical_bytes = None
                if dialect == "postgresql":
                    physical_bytes = (
                        await connection.execute(
                            text("SELECT pg_total_relation_size(:table_name)"),
                            {"table_name": table},
                        )
                    ).scalar_one()
                table_stats.append(
                    {
                        "table": table,
                        "rows": count,
                        "physical_bytes": physical_bytes,
                    }
                )
            checkpoints = (
                await connection.execute(
                    text(
                        """
                        SELECT COUNT(*) AS progress_rows,
                               COALESCE(SUM(checkpoint_count), 0) AS checkpoints
                        FROM experiment_run_progress
                        """
                    )
                )
            ).mappings().one()
        print(
            json.dumps(
                {
                    "dialect": dialect,
                    "candles": [dict(row) for row in candles],
                    "tables": table_stats,
                    "progress": dict(checkpoints),
                },
                default=str,
                ensure_ascii=False,
                indent=2,
            )
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
