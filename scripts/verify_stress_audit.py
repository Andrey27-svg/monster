from __future__ import annotations

import asyncio
import json

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from monster.common.config import get_settings
from monster.storage.database import create_database_engine


async def _mutation_is_rejected(engine, statement: str) -> bool:
    try:
        async with engine.begin() as connection:
            await connection.execute(text(statement))
    except DBAPIError as exc:
        return "immutable" in str(exc).lower()
    return False


async def main() -> None:
    engine = create_database_engine(get_settings().database_url)
    async with engine.connect() as connection:
        before = (
            await connection.execute(text("SELECT count(*) FROM stress_adversarial_audits"))
        ).scalar_one()
        size = (
            await connection.execute(
                text("SELECT pg_total_relation_size('stress_adversarial_audits')")
            )
        ).scalar_one()
    update_rejected = await _mutation_is_rejected(
        engine,
        "UPDATE stress_adversarial_audits SET status = status WHERE false = false",
    )
    delete_rejected = await _mutation_is_rejected(
        engine,
        "DELETE FROM stress_adversarial_audits WHERE false = false",
    )
    async with engine.connect() as connection:
        after = (
            await connection.execute(text("SELECT count(*) FROM stress_adversarial_audits"))
        ).scalar_one()
    result = {
        "rows_before": before,
        "rows_after": after,
        "relation_bytes": size,
        "update_rejected": update_rejected,
        "delete_rejected": delete_rejected,
        "immutable": update_rejected and delete_rejected and before == after,
    }
    print(json.dumps(result, indent=2))
    await engine.dispose()
    if not result["immutable"]:
        raise RuntimeError("stress audit immutability verification failed")


if __name__ == "__main__":
    asyncio.run(main())
