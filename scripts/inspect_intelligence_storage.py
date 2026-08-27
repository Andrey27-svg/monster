from __future__ import annotations

import asyncio
import json

from sqlalchemy import text

from monster.common.config import Settings
from monster.storage.database import create_database_engine


async def run() -> dict[str, object]:
    engine = create_database_engine(Settings().database_url)
    async with engine.connect() as connection:
        source_rows = (await connection.execute(text("""
            SELECT source_id, count(*) AS documents,
                   round(avg(octet_length(payload->>'raw_text'))) AS avg_raw_bytes,
                   round(avg(octet_length(payload->>'normalized_text'))) AS avg_normalized_bytes,
                   min(published_at) AS first_published,
                   max(published_at) AS last_published
            FROM external_documents GROUP BY source_id ORDER BY source_id
        """))).mappings().all()
        table_rows = (await connection.execute(text("""
            SELECT relname, pg_total_relation_size(oid) AS bytes
            FROM pg_class
            WHERE relnamespace=(SELECT oid FROM pg_namespace WHERE nspname=current_schema())
              AND relname LIKE 'external_%' AND relkind='r'
            ORDER BY relname
        """))).mappings().all()
    await engine.dispose()
    encode = lambda value: value.isoformat() if hasattr(value, "isoformat") else value
    return {
        "sources": [{key: encode(value) for key, value in row.items()} for row in source_rows],
        "tables": [dict(row) for row in table_rows],
        "total_bytes": sum(int(row["bytes"]) for row in table_rows),
    }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run()), ensure_ascii=False, indent=2, default=str))
