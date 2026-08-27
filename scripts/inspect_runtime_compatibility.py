"""Read-only PostgreSQL report for runtime schema compatibility evidence."""

from __future__ import annotations

import asyncio
import json

from sqlalchemy import text

from monster.api.app import SCHEMA_REVISION, _runtime_compatibility_evidence
from monster.common.config import Settings
from monster.runtime.compatibility import SchemaCompatibilityPolicy
from monster.storage.database import create_database_engine, create_session_factory
from monster.storage.forward import SQLAlchemyForwardRepository
from monster.storage.models import RuntimeTransitionEventRow
from monster.storage.runtime import SQLAlchemyRuntimeRepository


async def main() -> None:
    settings = Settings()
    engine = create_database_engine(settings.database_url)
    try:
        sessions = create_session_factory(engine)
        runtime_repository = SQLAlchemyRuntimeRepository(sessions)
        forward_repository = SQLAlchemyForwardRepository(sessions)
        evidence = await _runtime_compatibility_evidence(settings, forward_repository)
        latest = await runtime_repository.latest_session()
        anchor = await runtime_repository.latest_live_session()
        decision = SchemaCompatibilityPolicy().evaluate(
            anchor.get("schema_revision") if anchor else None,
            SCHEMA_REVISION,
            evidence,
        )
        latest_experiments = await forward_repository.list_experiments()
        async with sessions() as session:
            alembic_head = await session.scalar(text("SELECT version_num FROM alembic_version"))
            transitions = []
            if latest is not None:
                rows = (
                    await session.execute(
                        text(
                            "SELECT state, occurred_at, detail "
                            "FROM runtime_transition_events "
                            "WHERE session_id = :session_id ORDER BY occurred_at, id"
                        ),
                        {"session_id": latest["session_id"]},
                    )
                ).mappings().all()
                transitions = [dict(item) for item in rows]
        print(json.dumps({
            "alembic_head": alembic_head,
            "application_schema_revision": SCHEMA_REVISION,
            "latest_session": latest,
            "latest_session_transitions": transitions,
            "compatibility_anchor": anchor,
            "compatibility_decision": {
                "compatible": decision.compatible,
                "reason": decision.reason,
                "compatibility_class": (
                    decision.transition.compatibility_class.value
                    if decision.transition else None
                ),
                "affected_domains": (
                    [item.value for item in decision.transition.affected_domains]
                    if decision.transition else []
                ),
                "manifest_fingerprint": (
                    decision.transition.manifest_fingerprint if decision.transition else None
                ),
            },
            "financial_config_fingerprint": evidence.financial_config_fingerprint,
            "component_fingerprints": evidence.component_fingerprints,
            "active_forward_experiments": [
                {
                    "experiment_id": item.experiment_id,
                    "state": next(
                        value.state.value
                        for value in latest_experiments
                        if value.experiment_id == item.experiment_id
                    ),
                    "experiment_fingerprint": item.experiment_fingerprint,
                    "payload_fingerprint": item.payload_fingerprint,
                    "financial_config_fingerprint": item.financial_config_fingerprint,
                    "component_fingerprints": item.component_fingerprints,
                }
                for item in evidence.active_forward_experiments
            ],
        }, ensure_ascii=False, indent=2, default=str))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
