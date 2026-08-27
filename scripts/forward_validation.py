from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

from monster.api.app import APP_VERSION, SCHEMA_REVISION
from monster.common.config import get_settings
from monster.forward.models import ExperimentState
from monster.forward.benchmark import calendar_benchmarks
from monster.forward.protocol import frozen_component_fingerprints
from monster.forward.service import ForwardValidationService
from monster.storage.autopsy import SQLAlchemyAutopsyRepository
from monster.storage.database import create_database_engine, create_session_factory
from monster.storage.forward import SQLAlchemyForwardRepository
from monster.storage.candles import SQLAlchemyCandleRepository


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Manage preregistered append-only Phase 8.6 forward evidence"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create")
    create.add_argument("--name", required=True)
    create.add_argument("--account-id", default=None)
    for name in ("inspect", "seal", "start", "pause", "complete", "invalidate", "report", "milestones"):
        command = commands.add_parser(name)
        command.add_argument("--experiment-id", required=True)
    export = commands.add_parser("export")
    export.add_argument("--experiment-id", required=True)
    export.add_argument("--output", required=True)
    return parser.parse_args()


async def main() -> None:
    args = arguments()
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    sessions = create_session_factory(engine)
    repository = SQLAlchemyForwardRepository(sessions)
    service = ForwardValidationService(
        repository, autopsy_repository=SQLAlchemyAutopsyRepository(sessions)
    )
    now = datetime.now(UTC)
    components = frozen_component_fingerprints(settings)
    try:
        if args.command == "create":
            value = await service.create_experiment(
                name=args.name,
                account_id=args.account_id or settings.forward_account_id,
                universe=settings.market_symbols,
                venues=("BINANCE_SPOT", "BYBIT_SPOT_SHADOW"),
                component_fingerprints=components,
                baseline_version=settings.decision_version,
                risk_version=settings.risk_policy_version,
                code_version=APP_VERSION,
                schema_version=SCHEMA_REVISION,
                created_at=now,
            )
            output = value.model_dump(mode="json")
        elif args.command == "inspect":
            value = await repository.latest_experiment(args.experiment_id)
            if value is None:
                raise SystemExit("Forward experiment not found")
            output = {
                "experiment": value.model_dump(mode="json"),
                "audit": [item.model_dump(mode="json") for item in await repository.list_audit(args.experiment_id)],
                "enrollments": len(await repository.list_enrollments(args.experiment_id)),
                "results": len(await repository.list_results(args.experiment_id)),
            }
        elif args.command in {"seal", "start", "pause", "complete", "invalidate"}:
            state = {
                "seal": ExperimentState.SEALED,
                "start": ExperimentState.COLLECTING,
                "pause": ExperimentState.PAUSED,
                "complete": ExperimentState.COMPLETED,
                "invalidate": ExperimentState.INVALIDATED,
            }[args.command]
            value = await service.transition(
                args.experiment_id,
                state,
                at=now,
                current_config_fingerprint=(components["all"] if state in {ExperimentState.SEALED, ExperimentState.COLLECTING} else None),
            )
            output = value.model_dump(mode="json")
        elif args.command == "report":
            experiment = await repository.latest_experiment(args.experiment_id)
            if experiment is None:
                raise SystemExit("Forward experiment not found")
            benchmarks = await calendar_benchmarks(
                SQLAlchemyCandleRepository(sessions), experiment, as_of=now
            )
            output = (await service.report(args.experiment_id, as_of=now, benchmark_returns=benchmarks)).model_dump(mode="json")
        elif args.command == "milestones":
            await service.update_milestones(args.experiment_id, at=now)
            output = {
                "milestones": [item.model_dump(mode="json") for item in await repository.list_milestones(args.experiment_id)]
            }
        elif args.command == "export":
            dataset = await service.dataset(args.experiment_id, generated_at=now)
            path = Path(args.output).resolve()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(dataset.model_dump(mode="json"), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            output = {"output": str(path), "fingerprint": dataset.fingerprint, "items": len(dataset.items)}
        else:  # pragma: no cover
            raise SystemExit("Unsupported command")
        print(json.dumps(output, ensure_ascii=False, indent=2))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
