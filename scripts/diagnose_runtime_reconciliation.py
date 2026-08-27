"""Read-only reconciliation evidence report for the local PostgreSQL state."""

from __future__ import annotations

import asyncio
import json

from monster.common.config import Settings
from monster.runtime.reconciliation import ReconciliationEngine
from monster.runtime.repository import InMemoryRuntimeRepository
from monster.storage.database import create_database_engine, create_session_factory
from monster.storage.paper import SQLAlchemyPaperRepository
from monster.storage.risk import SQLAlchemyRiskRepository


async def run() -> None:
    engine = create_database_engine(Settings().database_url)
    try:
        sessions = create_session_factory(engine)
        result = await ReconciliationEngine(InMemoryRuntimeRepository()).reconcile(
            SQLAlchemyPaperRepository(sessions),
            SQLAlchemyRiskRepository(sessions),
            session_id="read-only-diagnostic",
            apply=False,
        )
        print(json.dumps(result.model_dump(mode="json"), ensure_ascii=False, indent=2))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())
