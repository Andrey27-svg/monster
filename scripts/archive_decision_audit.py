from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from monster.common.config import get_settings
from monster.decision.archive import DecisionAuditArchiveService
from monster.experiment.configuration import resource_policy_from_settings
from monster.experiment.resource import (
    ESTIMATED_COLD_ARCHIVE_ROW_BYTES,
    ResourceGovernor,
)
from monster.storage.database import create_database_engine, create_session_factory
from monster.storage.decision import SQLAlchemyDecisionRepository
from monster.storage.experiment import SQLAlchemyExperimentRepository


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Immutable decision audit archive")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create")
    create.add_argument("--experiment-id", required=True)
    create.add_argument("--output", type=Path, required=True)
    verify = commands.add_parser("verify")
    verify.add_argument("--archive", type=Path, required=True)
    sample = commands.add_parser("sample")
    sample.add_argument("--archive", type=Path, required=True)
    sample.add_argument("--limit", type=int, default=3)
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    if args.command == "verify":
        print(
            json.dumps(
                DecisionAuditArchiveService.verify(args.archive).model_dump(mode="json"),
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    if args.command == "sample":
        values = []
        for index, record in enumerate(DecisionAuditArchiveService.read(args.archive)):
            if index >= args.limit:
                break
            values.append(record.model_dump(mode="json"))
        print(json.dumps(values, ensure_ascii=False, indent=2))
        return
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    try:
        sessions = create_session_factory(engine)
        experiments = SQLAlchemyExperimentRepository(sessions)
        estimated_decisions = sum(
            run.metrics.decisions.total
            for run in await experiments.list_runs(args.experiment_id)
            if run.metrics is not None
        )
        ResourceGovernor(resource_policy_from_settings(settings)).ensure_estimated_audit_storage(
            hot_bytes=0,
            cold_archive_bytes=(
                estimated_decisions * ESTIMATED_COLD_ARCHIVE_ROW_BYTES
            ),
            write_buffer_bytes=64 * 1024,
        )
        service = DecisionAuditArchiveService(
            experiments,
            SQLAlchemyDecisionRepository(sessions),
        )
        manifest = await service.create(args.experiment_id, args.output)
        print(json.dumps(manifest.model_dump(mode="json"), ensure_ascii=False, indent=2))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
