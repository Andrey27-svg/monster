from __future__ import annotations

import asyncio
import json

from sqlalchemy import text

from monster.common.config import get_settings
from monster.storage.database import create_database_engine, create_session_factory


async def main() -> None:
    engine = create_database_engine(get_settings().database_url)
    sessions = create_session_factory(engine)
    try:
        async with sessions() as session:
            relations = (await session.execute(text("""
                SELECT c.relname, pg_total_relation_size(c.oid) AS bytes
                FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname=current_schema() AND c.relkind='r' AND c.relname LIKE 'forward_%'
                ORDER BY c.relname
            """))).mappings().all()
            counts = (await session.execute(text("""
                SELECT
                  (SELECT count(*) FROM forward_experiments) experiments,
                  (SELECT count(*) FROM forward_trade_enrollments) enrollments,
                  (SELECT count(*) FROM forward_trade_results) results,
                  (SELECT count(*) FROM forward_autopsy_links) autopsy_links,
                  (SELECT count(*) FROM forward_milestones) milestones,
                  (SELECT count(*) FROM forward_audit_events) audit
            """))).mappings().one()
            triggers = (await session.scalars(text("""
                SELECT tgname FROM pg_trigger
                WHERE NOT tgisinternal AND tgrelid::regclass::text LIKE 'forward_%'
                ORDER BY tgname
            """))).all()
        mutation_rejected = False
        async with sessions() as session:
            try:
                await session.execute(text("""
                    UPDATE forward_experiments SET name='forbidden-mutation-probe'
                    WHERE experiment_id='865af814-d8c4-5024-8758-fc0c76d6b689'
                """))
                await session.commit()
            except Exception:
                mutation_rejected = True
                await session.rollback()
        print(json.dumps({
            "relations": [dict(item) for item in relations],
            "total_relation_bytes": sum(item["bytes"] for item in relations),
            "counts": dict(counts),
            "immutable_triggers": list(triggers),
            "mutation_rejected": mutation_rejected,
        }, ensure_ascii=False, indent=2))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
