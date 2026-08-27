"""Explicit offline maintenance workflow for the sealed Phase 8.6 ledger.

Dry-run is the default and writes nothing to PostgreSQL. APPLY requires both
``--apply`` and the exact confirmation phrase. This module never starts Monster.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import socket
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text

from monster.common.config import get_settings
from monster.common.fingerprint import fingerprint
from monster.integrity.bootstrap import ForwardBootstrapExpectations, ForwardIntegrityBootstrapService
from monster.storage.database import create_database_engine, create_session_factory
from monster.storage.forward import SQLAlchemyForwardRepository
from monster.storage.integrity import SQLAlchemyForwardIntegrityRepository


EXPERIMENT_ID = "865af814-d8c4-5024-8758-fc0c76d6b689"
EXPERIMENT_FINGERPRINT = "bc57bb214150cd7a5718ebe907150fe12e32eb606501bfbe669b42231ff89021"
BASELINE_FINGERPRINT = "656b663e53a9dfa4041606648434aab1133168b0d83604cda0040cd229091445"
FINANCIAL_CONFIG_FINGERPRINT = "a414e48889bcedb869566a997ce6e7843756852959fdcc706345757c55b4d59d"
CONFIRMATION = "APPLY_VERIFIED_FORWARD_LEDGER_BOOTSTRAP"


def _port_open(port: int = 8000) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as value:
        value.settimeout(0.2)
        return value.connect_ex(("127.0.0.1", port)) == 0


async def run(args: argparse.Namespace) -> dict:
    if args.apply and args.confirm != CONFIRMATION:
        raise SystemExit(f"APPLY blocked: --confirm must equal {CONFIRMATION}")
    if args.apply and _port_open():
        raise SystemExit("APPLY blocked: port 8000 is in use; production must remain stopped")
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    try:
        sessions = create_session_factory(engine)
        async with engine.connect() as connection:
            db_revision = await connection.scalar(text("SELECT version_num FROM alembic_version"))
        forward = SQLAlchemyForwardRepository(sessions)
        integrity = SQLAlchemyForwardIntegrityRepository(sessions)
        service = ForwardIntegrityBootstrapService(forward, integrity)
        expectations = ForwardBootstrapExpectations(
            experiment_id=args.experiment_id,
            experiment_fingerprint=args.experiment_fingerprint,
            baseline_fingerprint=args.baseline_fingerprint,
            financial_config_fingerprint=args.financial_config_fingerprint,
            expected_completed_count=args.expected_count,
            acknowledged_completed_count=args.acknowledge_count,
        )
        now = datetime.now(UTC)
        results_before = await forward.list_results(args.experiment_id)
        enrollments_before = await forward.list_enrollments(args.experiment_id)
        financial_evidence_before = fingerprint({
            "results": [item.fingerprint for item in results_before],
            "enrollments": [item.fingerprint for item in enrollments_before],
        })
        if not args.apply:
            plan = await service.plan(expectations, db_revision=str(db_revision), generated_at=now)
            payload = {
                "mode": "DRY_RUN", "writes_performed": False,
                **plan.model_dump(mode="json", exclude={"planned_events"}),
                "planned_event_details": [
                    {
                        "event_type": item.event_type.value,
                        "enrollment_id": item.enrollment_id,
                        "trade_id": item.trade_id,
                        "event_time": item.event_time,
                        "recorded_at": item.recorded_at,
                        "sequence": item.sequence,
                        "source": item.source,
                        "reason": item.reason,
                        "fingerprint": item.fingerprint,
                    }
                    for item in plan.planned_events
                ],
                "source_evidence_fingerprint_before": financial_evidence_before,
            }
        else:
            result = await service.apply(expectations, db_revision=str(db_revision), applied_at=now)
            results_after = await forward.list_results(args.experiment_id)
            enrollments_after = await forward.list_enrollments(args.experiment_id)
            financial_evidence_after = fingerprint({
                "results": [item.fingerprint for item in results_after],
                "enrollments": [item.fingerprint for item in enrollments_after],
            })
            payload = {
                "mode": "APPLY",
                "writes_performed": bool(result.appended_events or result.checkpoint_created),
                "appended_events": result.appended_events,
                "checkpoint_created": result.checkpoint_created,
                "idempotent_noop": result.idempotent_noop,
                "identity_equality": result.identity_equality,
                "checkpoint": result.checkpoint.model_dump(mode="json") if result.checkpoint else None,
                "snapshot": result.snapshot.model_dump(mode="json"),
                "plan": result.plan.model_dump(mode="json", exclude={"planned_events"}),
                "financial_evidence_fingerprint_before": financial_evidence_before,
                "financial_evidence_fingerprint_after": financial_evidence_after,
                "financial_evidence_unchanged": financial_evidence_before == financial_evidence_after,
            }
        output = Path(args.output or (
            "artifacts/phase9_5_1a/bootstrap_apply.json"
            if args.apply else "artifacts/phase9_5_1a/bootstrap_dry_run.json"
        ))
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        payload["artifact"] = str(output)
        return payload
    finally:
        await engine.dispose()


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description=__doc__)
    value.add_argument("--apply", action="store_true")
    value.add_argument("--confirm")
    value.add_argument("--experiment-id", default=EXPERIMENT_ID)
    value.add_argument("--experiment-fingerprint", default=EXPERIMENT_FINGERPRINT)
    value.add_argument("--baseline-fingerprint", default=BASELINE_FINGERPRINT)
    value.add_argument("--financial-config-fingerprint", default=FINANCIAL_CONFIG_FINGERPRINT)
    value.add_argument("--expected-count", type=int, default=11)
    value.add_argument("--acknowledge-count", type=int)
    value.add_argument("--output")
    return value


def main() -> int:
    payload = asyncio.run(run(parser().parse_args()))
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return 0 if not payload.get("blocked_reasons") else 2


if __name__ == "__main__":
    raise SystemExit(main())
