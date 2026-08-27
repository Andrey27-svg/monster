from __future__ import annotations

import asyncio
import json

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from monster.common.config import get_settings
from monster.storage.database import create_database_engine


TABLES = ("trade_autopsies", "experience_records", "autopsy_audit_events")


async def rejected(engine, statement: str) -> bool:
    """Execute inside an always-rolled-back transaction and report trigger rejection."""
    async with engine.connect() as connection:
        transaction = await connection.begin()
        try:
            try:
                await connection.execute(text(statement))
                return False
            except DBAPIError:
                return True
        finally:
            await transaction.rollback()


async def main() -> None:
    engine = create_database_engine(get_settings().database_url)
    try:
        async with engine.connect() as connection:
            rows = (await connection.execute(text("""
                SELECT c.relname,
                       (SELECT count(*) FROM trade_autopsies) AS autopsies,
                       (SELECT count(*) FROM experience_records) AS experiences,
                       (SELECT count(*) FROM autopsy_audit_events) AS audit_events,
                       pg_total_relation_size(c.oid) AS bytes
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = current_schema()
                  AND c.relkind = 'r'
                  AND c.relname IN ('trade_autopsies', 'experience_records', 'autopsy_audit_events')
                ORDER BY c.relname
            """))).mappings().all()
        checks = {}
        for table in TABLES:
            checks[table] = {
                "update_rejected": await rejected(
                    engine,
                    f"UPDATE {table} SET created_at = created_at "
                    f"WHERE ctid = (SELECT ctid FROM {table} LIMIT 1)",
                ),
                "delete_rejected": await rejected(
                    engine,
                    f"DELETE FROM {table} WHERE ctid = (SELECT ctid FROM {table} LIMIT 1)",
                ),
            }
        print(json.dumps({"relations": [dict(row) for row in rows], "immutability": checks}, indent=2))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
