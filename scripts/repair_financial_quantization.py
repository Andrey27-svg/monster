"""Explicit scoped Phase 9.5.1B financial quantity repair maintenance tool.

Dry-run is the default. APPLY writes only idempotent append-only recovery audit
events for the two confirmed position IDs; it never updates money, fills,
positions, forward results, or the forward ledger.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import socket
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal, getcontext
from pathlib import Path

from sqlalchemy import text

from monster.common.config import get_settings
from monster.common.fingerprint import fingerprint
from monster.financial.repair import (
    REPAIR_EVENT_TYPE,
    plan_quantity_repair,
    repair_event_values,
)
from monster.integrity.service import ForwardIntegrityService
from monster.runtime.reconciliation import ReconciliationEngine
from monster.runtime.repository import InMemoryRuntimeRepository
from monster.storage.database import create_database_engine, create_session_factory
from monster.storage.forward import SQLAlchemyForwardRepository
from monster.storage.integrity import SQLAlchemyForwardIntegrityRepository
from monster.storage.paper import SQLAlchemyPaperRepository
from monster.storage.risk import SQLAlchemyRiskRepository
from monster.storage.runtime import SQLAlchemyRuntimeRepository


EXPERIMENT_ID = "865af814-d8c4-5024-8758-fc0c76d6b689"
EXPECTED_REVISION = "20260821_0025"
TARGET_POSITION_IDS = (
    "00fd18ac-cab3-4847-b093-b323b1698b63",
    "a45a9b5b-dffc-409c-a0b6-052700751802",
)


def _port_open(port: int = 8000) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as value:
        value.settimeout(0.2)
        return value.connect_ex(("127.0.0.1", port)) == 0


def _snapshot(*, account, positions, fills, results, integrity, experiment) -> dict:
    open_positions = [item for item in positions if item.status.value == "open"]
    return {
        "cash": account.cash_balance,
        "book_equity": account.cash_balance + sum(
            (item.current_notional for item in open_positions), Decimal("0")
        ),
        "realized_pnl": account.realized_pnl,
        "fees": account.total_fees,
        "turnover": sum((item.turnover_rub for item in results), Decimal("0")),
        "positions_count": len(positions),
        "open_positions": len(open_positions),
        "closed_positions": len(positions) - len(open_positions),
        "forward_n": integrity.authoritative_n,
        "ledger_last_sequence": integrity.ledger_last_sequence,
        "ledger_fingerprint": integrity.ledger_fingerprint,
        "experiment_fingerprint": experiment.fingerprint,
        "baseline_fingerprint": experiment.frozen.baseline_fingerprint,
        "financial_config_fingerprint": experiment.config_fingerprint,
        "financial_rows_fingerprint": fingerprint({
            "account": account.model_dump(mode="python"),
            "positions": [item.model_dump(mode="python") for item in positions],
            "fills": [item.model_dump(mode="python") for item in fills],
            "results": [item.model_dump(mode="python") for item in results],
        }),
    }


def _deltas(before: dict, after: dict) -> dict:
    numeric = ("cash", "book_equity", "realized_pnl", "fees", "turnover", "forward_n")
    return {
        **{f"{key}_delta": after[key] - before[key] for key in numeric},
        "ledger_fingerprint_unchanged": before["ledger_fingerprint"] == after["ledger_fingerprint"],
        "experiment_fingerprint_unchanged": before["experiment_fingerprint"] == after["experiment_fingerprint"],
        "baseline_fingerprint_unchanged": before["baseline_fingerprint"] == after["baseline_fingerprint"],
        "financial_config_fingerprint_unchanged": before["financial_config_fingerprint"] == after["financial_config_fingerprint"],
        "financial_rows_fingerprint_unchanged": before["financial_rows_fingerprint"] == after["financial_rows_fingerprint"],
    }


async def run(args: argparse.Namespace) -> dict:
    confirmed = tuple(sorted(set(args.confirm_position_id or ())))
    if args.apply and confirmed != tuple(sorted(TARGET_POSITION_IDS)):
        raise SystemExit(
            "APPLY blocked: --confirm-position-id must name each of the two exact approved IDs"
        )
    if args.apply and _port_open():
        raise SystemExit("APPLY blocked: port 8000 is in use")

    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    detected_at = datetime.now(UTC)
    try:
        sessions = create_session_factory(engine)
        async with engine.connect() as connection:
            db_revision = str(await connection.scalar(text(
                "SELECT version_num FROM alembic_version"
            )))
            precision_rows = (await connection.execute(text("""
                SELECT table_name, column_name, data_type,
                       numeric_precision, numeric_scale
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name IN ('paper_accounts','paper_positions','paper_transactions')
                  AND (data_type = 'numeric' OR column_name IN ('quantity','status'))
                ORDER BY table_name, ordinal_position
            """))).mappings().all()
        if db_revision != EXPECTED_REVISION:
            raise SystemExit(f"blocked: DB revision {db_revision} != {EXPECTED_REVISION}")

        paper = SQLAlchemyPaperRepository(sessions, account_id=settings.forward_account_id)
        risk = SQLAlchemyRiskRepository(sessions)
        runtime = SQLAlchemyRuntimeRepository(sessions)
        forward = SQLAlchemyForwardRepository(sessions)
        integrity_service = ForwardIntegrityService(
            SQLAlchemyForwardIntegrityRepository(sessions)
        )
        experiment = await forward.latest_experiment(EXPERIMENT_ID)
        if experiment is None:
            raise SystemExit("blocked: Phase 8.6 experiment not found")
        latest_session = await runtime.latest_session()
        if latest_session is None:
            raise SystemExit("blocked: no durable runtime session for audit anchoring")

        account = await paper.get_account()
        positions = await paper.list_positions()
        fills = tuple(await paper.list_fills())
        results = await forward.list_results(EXPERIMENT_ID)
        integrity_before = await integrity_service.snapshot(
            EXPERIMENT_ID, now=detected_at, record_checkpoint=False
        )
        before = _snapshot(
            account=account, positions=positions, fills=fills, results=results,
            integrity=integrity_before, experiment=experiment,
        )
        plans = {
            item.position_id: plan_quantity_repair(
                item, fills, detected_at=detected_at
            )
            for item in positions
        }
        targets = [plans[value] for value in TARGET_POSITION_IDS if value in plans]
        if len(targets) != len(TARGET_POSITION_IDS):
            raise SystemExit("blocked: one or more approved positions are missing")

        classifications = Counter(item.classification for item in plans.values())
        closed_nonzero = [
            item.position_id for item in positions
            if item.status.value == "closed" and item.quantity != Decimal("0")
        ]
        negative = [item.position_id for item in positions if item.quantity < 0]
        status_mismatch = [
            item.position_id for item in positions
            if (item.status.value == "closed" and item.quantity != 0)
            or (item.status.value == "open" and item.quantity <= 0)
        ]
        repair_candidates = [
            item.position_id for item in plans.values() if item.repair_eligible
        ]
        additional = sorted(set(repair_candidates) - set(TARGET_POSITION_IDS))
        position_by_id = {item.position_id: item for item in positions}
        affected_row_export = []
        database_rounding_proof = []
        async with engine.connect() as connection:
            for item in targets:
                target_fills = [
                    fill for fill in fills if fill.position_id == item.position_id
                ]
                opening = next(
                    fill for fill in target_fills
                    if fill.action.value == "OPEN_LONG" and fill.fill_status != "REJECTED"
                )
                first_close = next(
                    fill for fill in target_fills
                    if fill.action.value in {"CLOSE", "PARTIAL_CLOSE"}
                    and fill.fill_status != "REJECTED"
                )
                raw_partial = opening.quantity * (first_close.requested_fraction or Decimal("1"))
                cast_value = await connection.scalar(
                    text("SELECT CAST(:value AS NUMERIC(38,18))"),
                    {"value": str(raw_partial)},
                )
                running = opening.quantity
                arithmetic = []
                for exit_quantity in item.exit_quantities:
                    result = running - exit_quantity
                    arithmetic.append({
                        "minuend": running,
                        "subtrahend": exit_quantity,
                        "result": result,
                    })
                    running = result
                database_rounding_proof.append({
                    "position_id": item.position_id,
                    "entry_times_fraction_raw_decimal": raw_partial,
                    "postgres_numeric_38_18_cast": cast_value,
                    "stored_first_exit_quantity": first_close.quantity,
                    "independent_stored_remaining_used_by_final_exit": item.exit_quantities[-1],
                    "arithmetic_subtractions": arithmetic,
                })
                affected_row_export.append({
                    "position": position_by_id[item.position_id].model_dump(mode="json"),
                    "transactions": [fill.model_dump(mode="json") for fill in target_fills],
                })

        reconciliation_preview = await ReconciliationEngine(
            InMemoryRuntimeRepository()
        ).reconcile(
            paper, risk, session_id="phase9-5-1b-preview", apply=False
        )
        recovery_before = await runtime.list_recovery_events()
        existing_repair_keys = {
            item["event_key"] for item in recovery_before
            if item["event_type"] == REPAIR_EVENT_TYPE
        }

        appended = 0
        if args.apply:
            if not all(item.repair_eligible for item in targets):
                raise SystemExit("APPLY blocked: target repair evidence is not sufficient")
            if any(
                value != Decimal("0")
                for item in targets
                for value in (
                    item.cash_delta_if_repaired,
                    item.pnl_delta_if_repaired,
                    item.fees_delta_if_repaired,
                    item.turnover_delta_if_repaired,
                )
            ):
                raise SystemExit("APPLY blocked: target money delta is non-zero")
            for item in targets:
                appended += int(await runtime.append_recovery_event(
                    repair_event_values(
                        item,
                        session_id=latest_session["session_id"],
                        applied_at=detected_at,
                    )
                ))

        account_after = await paper.get_account()
        positions_after = await paper.list_positions()
        fills_after = tuple(await paper.list_fills())
        results_after = await forward.list_results(EXPERIMENT_ID)
        integrity_after = await integrity_service.snapshot(
            EXPERIMENT_ID, now=datetime.now(UTC), record_checkpoint=False
        )
        after = _snapshot(
            account=account_after, positions=positions_after, fills=fills_after,
            results=results_after, integrity=integrity_after,
            experiment=await forward.latest_experiment(EXPERIMENT_ID),
        )
        reconciliation_after = await ReconciliationEngine(
            InMemoryRuntimeRepository()
        ).reconcile(
            paper, risk, session_id="phase9-5-1b-after", apply=False
        )
        drift = _deltas(before, after)
        if args.apply and (
            reconciliation_after.status.value != "CONSISTENT"
            or any(drift[key] != 0 for key in (
                "cash_delta", "book_equity_delta", "realized_pnl_delta",
                "fees_delta", "turnover_delta", "forward_n_delta",
            ))
            or not all(value for key, value in drift.items() if key.endswith("_unchanged"))
        ):
            raise RuntimeError("post-repair verification failed closed")

        recovery_after = await runtime.list_recovery_events()
        repair_events = [
            item for item in recovery_after
            if item["event_type"] == REPAIR_EVENT_TYPE
            and item["event_key"] not in existing_repair_keys
        ]
        payload = {
            "mode": "APPLY" if args.apply else "DRY_RUN",
            "writes_performed": bool(appended),
            "db_revision": db_revision,
            "generated_at": detected_at,
            "targets": [item.model_dump(mode="json") for item in targets],
            "scan": {
                "all_positions": len(positions),
                "closed_positions_with_nonzero_quantity": closed_nonzero,
                "negative_position_quantities": negative,
                "status_quantity_mismatches": status_mismatch,
                "classification_counts": dict(sorted(classifications.items())),
                "repair_candidate_ids": sorted(repair_candidates),
                "additional_report_only_ids": additional,
            },
            "database_precision": [dict(item) for item in precision_rows],
            "decimal_context": {
                "precision": getcontext().prec,
                "rounding": getcontext().rounding,
                "emin": getcontext().Emin,
                "emax": getcontext().Emax,
            },
            "database_rounding_proof": database_rounding_proof,
            "affected_row_export": affected_row_export,
            "reconciliation_before_stored": latest_session["reconciliation_status"],
            "reconciliation_preview_with_policy": reconciliation_preview.model_dump(mode="json"),
            "reconciliation_after": reconciliation_after.model_dump(mode="json"),
            "before": before,
            "after": after,
            "drift": drift,
            "financial_rows_changed": 0,
            "audit_events_appended": appended,
            "new_audit_events": repair_events,
            "idempotent_noop": bool(args.apply and appended == 0),
            "historical_n_13": "UNVERIFIED",
            "production_started": False,
            "forward_collection_started": False,
        }
        output = Path(args.output or (
            "artifacts/phase9_5_1b/repair_apply.json"
            if args.apply else "artifacts/phase9_5_1b/repair_dry_run.json"
        ))
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        payload["artifact"] = str(output)
        return payload
    finally:
        await engine.dispose()


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description=__doc__)
    value.add_argument("--apply", action="store_true")
    value.add_argument("--confirm-position-id", action="append")
    value.add_argument("--output")
    return value


def main() -> int:
    print(json.dumps(
        asyncio.run(run(parser().parse_args())),
        ensure_ascii=False, indent=2, default=str,
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
