from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from monster.research_trial.models import IntegrityStatus, InvalidationReason
from monster.research_trial.repository import FileResearchTrialRepository
from monster.research_trial.service import ResearchTrialService


def _json_value(value: str) -> Any:
    stripped = value.lstrip()
    path = Path(value)
    text = value if stripped.startswith(("{", "[", '"')) or value in {"true", "false", "null"} else path.read_text(encoding="utf-8")
    return json.loads(text)


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description="Research Trial Ledger v1")
    value.add_argument("--root", type=Path, default=Path("artifacts/research_trials"))
    commands = value.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create", help="Create a DRAFT from a JSON object or file")
    create.add_argument("--input", required=True, type=_json_value)
    inspect = commands.add_parser("inspect")
    inspect.add_argument("trial_id")
    seal = commands.add_parser("seal")
    seal.add_argument("trial_id")
    start = commands.add_parser("start")
    start.add_argument("trial_id")
    complete = commands.add_parser("complete")
    complete.add_argument("trial_id")
    complete.add_argument("--primary-value", required=True, type=_json_value)
    complete.add_argument("--secondary", default={}, type=_json_value)
    complete.add_argument("--artifact", action="append", default=[])
    invalidate = commands.add_parser("invalidate")
    invalidate.add_argument("trial_id")
    invalidate.add_argument("--reason", required=True, type=InvalidationReason, choices=tuple(InvalidationReason))
    invalidate.add_argument("--details", default="")
    verify = commands.add_parser("verify")
    verify.add_argument("trial_id")
    verify.add_argument("--environment", action="store_true", help="Also compare current Git state with sealed code")
    commands.add_parser("list")
    return value


def output(value: Any) -> None:
    payload = value.model_dump(mode="json") if hasattr(value, "model_dump") else value
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2))


def main() -> int:
    args = parser().parse_args()
    repository = FileResearchTrialRepository(args.root)
    service = ResearchTrialService(repository)
    try:
        if args.command == "create":
            output(service.create(**args.input))
        elif args.command == "inspect":
            output({
                "trial": service.inspect(args.trial_id).model_dump(mode="json"),
                "events": [event.model_dump(mode="json") for event in repository.read_events(args.trial_id)],
                "result": (result.model_dump(mode="json") if (result := repository.read_result(args.trial_id)) else None),
            })
        elif args.command == "seal":
            output(service.seal(args.trial_id))
        elif args.command == "start":
            output(service.start(args.trial_id))
        elif args.command == "complete":
            trial = service.inspect(args.trial_id)
            output(service.complete(
                args.trial_id, primary_metric_name=trial.primary_metric,
                primary_metric_value=args.primary_value, secondary_metrics=args.secondary,
                artifact_references=tuple(args.artifact), integrity_status=IntegrityStatus.VERIFIED,
            ))
        elif args.command == "invalidate":
            output(service.invalidate(args.trial_id, reason=args.reason, details=args.details))
        elif args.command == "verify":
            report = service.verify(args.trial_id)
            environment = service.verify_environment(args.trial_id) if args.environment else None
            output({"artifact": report.model_dump(mode="json"), "environment": environment.model_dump(mode="json") if environment else None})
            return 0 if report.valid and (environment is None or environment.reproducible) else 2
        elif args.command == "list":
            output({"trial_ids": repository.list_trial_ids()})
    except (ValueError, RuntimeError) as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
