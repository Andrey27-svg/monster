"""Read-only coverage and financial-corruption forensics for Phase 9.5.1A.

This maintenance helper never starts the application and never opens a write
transaction.  It records only a JSON artifact on the local filesystem.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select

from monster.common.config import get_settings
from monster.forward.service import ForwardValidationService
from monster.forward.models import AuditEventType
from monster.observability.coverage import ForwardCoverageService
from monster.paper.models import PaperAction, PositionStatus
from monster.runtime.reconciliation import ReconciliationEngine
from monster.runtime.repository import InMemoryRuntimeRepository
from monster.storage.coverage import SQLAlchemyCoverageEvidenceRepository
from monster.storage.database import create_database_engine, create_session_factory
from monster.storage.forward import SQLAlchemyForwardRepository
from monster.storage.funnel import SQLAlchemyFunnelEventRepository
from monster.storage.models import RuntimeTransitionEventRow
from monster.storage.paper import SQLAlchemyPaperRepository
from monster.storage.risk import SQLAlchemyRiskRepository


EXPERIMENT_ID = "865af814-d8c4-5024-8758-fc0c76d6b689"
HISTORICAL_WALL_SECONDS = 790_957
AFFECTED_POSITION_IDS = (
    "00fd18ac-cab3-4847-b093-b323b1698b63",
    "a45a9b5b-dffc-409c-a0b6-052700751802",
)


def _json(value):
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(type(value).__name__)


async def run() -> dict[str, object]:
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    try:
        sessions = create_session_factory(engine)
        forward = SQLAlchemyForwardRepository(sessions)
        experiments = await forward.list_experiments()
        experiment = next(
            item for item in experiments if item.experiment_id == EXPERIMENT_ID
        )
        sealed_at = (experiment.sealed_at or experiment.created_at).astimezone(UTC)
        historical_as_of = sealed_at + timedelta(seconds=HISTORICAL_WALL_SECONDS)

        coverage = await ForwardCoverageService(
            SQLAlchemyCoverageEvidenceRepository(sessions),
            SQLAlchemyFunnelEventRepository(sessions),
            forward,
        ).snapshot(
            now=historical_as_of,
            window="all",
            experiment_id=EXPERIMENT_ID,
        )
        report = await ForwardValidationService(forward).report(
            EXPERIMENT_ID, as_of=historical_as_of
        )
        forward_audit = await forward.list_audit(EXPERIMENT_ID)
        starts = sorted(
            item.occurred_at
            for item in forward_audit
            if item.event_type is AuditEventType.RUNTIME_LIVE_STARTED
            and item.occurred_at <= historical_as_of
        )
        stops = sorted(
            item.occurred_at
            for item in forward_audit
            if item.event_type is AuditEventType.RUNTIME_OFFLINE_STARTED
            and item.occurred_at <= historical_as_of
        )
        legacy_intervals = []
        for index, start in enumerate(starts):
            end = next(
                (
                    item
                    for item in stops
                    if item >= start
                    and (index == len(starts) - 1 or item < starts[index + 1])
                ),
                historical_as_of,
            )
            legacy_intervals.append((start, end))
        merged_intervals = []
        for start, end in sorted(legacy_intervals):
            if merged_intervals and start <= merged_intervals[-1][1]:
                merged_intervals[-1] = (
                    merged_intervals[-1][0], max(merged_intervals[-1][1], end)
                )
            else:
                merged_intervals.append((start, end))
        forward_audit_union_seconds = sum(
            max(0, int((end - start).total_seconds()))
            for start, end in merged_intervals
        )

        paper = SQLAlchemyPaperRepository(
            sessions, account_id=settings.forward_account_id
        )
        risk = SQLAlchemyRiskRepository(sessions)
        reconciliation = await ReconciliationEngine(
            InMemoryRuntimeRepository()
        ).reconcile(
            paper,
            risk,
            session_id="phase9-5-1a-read-only-audit",
            apply=False,
        )
        account = await paper.get_account()
        positions = {item.position_id: item for item in await paper.list_positions()}
        fills = await paper.list_fills()
        enrollments = await forward.list_enrollments(EXPERIMENT_ID)
        results = await forward.list_results(EXPERIMENT_ID)
        enrollment_by_trade = {item.trade_id: item for item in enrollments}
        result_by_trade = {item.trade_id: item for item in results}

        async with sessions() as session:
            transition_rows = (
                await session.scalars(
                    select(RuntimeTransitionEventRow).order_by(
                        RuntimeTransitionEventRow.occurred_at,
                        RuntimeTransitionEventRow.id,
                    )
                )
            ).all()

        affected = []
        for position_id in AFFECTED_POSITION_IDS:
            position = positions.get(position_id)
            position_fills = [item for item in fills if item.position_id == position_id]
            opening = next(
                (
                    item
                    for item in position_fills
                    if item.action is PaperAction.OPEN_LONG
                    and item.fill_status != "REJECTED"
                ),
                None,
            )
            closes = [
                item
                for item in position_fills
                if item.action in {PaperAction.CLOSE, PaperAction.PARTIAL_CLOSE}
                and item.fill_status != "REJECTED"
            ]
            if opening is None or position is None:
                expected = None
            else:
                remaining = opening.quantity - sum(
                    (item.quantity for item in closes), Decimal("0")
                )
                expected = {
                    "quantity": remaining,
                    "status": (
                        PositionStatus.CLOSED.value
                        if remaining == 0
                        else PositionStatus.OPEN.value
                    ),
                    "realized_pnl": sum(
                        (item.realized_pnl_rub for item in closes), Decimal("0")
                    ),
                    "fees_paid": opening.fee_rub
                    + sum((item.fee_rub for item in closes), Decimal("0")),
                    "current_notional": (
                        position.average_entry_price
                        * remaining
                        * opening.rub_per_usdt
                    ),
                    "closed_at": max(
                        (item.timestamp for item in closes), default=None
                    ),
                }
            transition_evidence = []
            for row in transition_rows:
                detail = json.dumps(row.detail, default=_json, sort_keys=True)
                if position_id in detail:
                    transition_evidence.append(
                        {
                            "session_id": row.session_id,
                            "state": row.state,
                            "occurred_at": row.occurred_at,
                            "detail": row.detail,
                        }
                    )
            result = result_by_trade.get(position_id)
            enrollment = enrollment_by_trade.get(position_id)
            affected.append(
                {
                    "position_id": position_id,
                    "symbol": position.symbol.value if position else None,
                    "actual": (
                        {
                            "quantity": position.quantity,
                            "status": position.status.value,
                            "realized_pnl": position.realized_pnl,
                            "fees_paid": position.fees_paid,
                            "current_notional": position.current_notional,
                            "closed_at": position.closed_at,
                        }
                        if position
                        else None
                    ),
                    "expected_from_transactions": expected,
                    "fills": [
                        {
                            "transaction_id": item.transaction_id,
                            "command_id": item.command_id,
                            "timestamp": item.timestamp,
                            "action": item.action.value,
                            "quantity": item.quantity,
                            "fee_rub": item.fee_rub,
                            "realized_pnl_rub": item.realized_pnl_rub,
                            "balance_before": item.balance_before,
                            "balance_after": item.balance_after,
                            "fill_status": item.fill_status,
                        }
                        for item in position_fills
                    ],
                    "runtime_transition_evidence": transition_evidence,
                    "phase8_6_enrollment_id": (
                        enrollment.enrollment_id if enrollment else None
                    ),
                    "phase8_6_result_id": result.result_id if result else None,
                    "phase8_6_result_fingerprint": (
                        result.fingerprint if result else None
                    ),
                    "phase8_6_result_net_pnl_rub": (
                        result.net_pnl_rub if result else None
                    ),
                }
            )

        payload = {
            "mode": "READ_ONLY_DIAGNOSTIC",
            "generated_at": datetime.now(UTC),
            "coverage": {
                "historical_as_of": historical_as_of,
                "window_start": coverage.window_start,
                "window_end": coverage.window_end,
                "calendar_seconds": coverage.calendar_seconds,
                "runtime_transition_live_seconds": coverage.live_seconds.value,
                "runtime_transition_live_percentage": (
                    coverage.live_coverage_percentage.value
                ),
                "forward_audit_wall_seconds": report.runtime_wall_seconds,
                "forward_audit_live_seconds": report.runtime_live_seconds,
                "forward_audit_offline_seconds": report.runtime_offline_seconds,
                "forward_audit_live_percentage": round(
                    report.runtime_live_seconds
                    * 100
                    / report.runtime_wall_seconds,
                    6,
                ),
                "runtime_transition_source": coverage.live_seconds.source,
                "forward_audit_source": (
                    "forward_audit_events:RUNTIME_LIVE_STARTED/RUNTIME_OFFLINE_STARTED"
                ),
                "forward_audit_live_start_events": len(starts),
                "forward_audit_offline_start_events": len(stops),
                "forward_audit_legacy_interval_count": len(legacy_intervals),
                "forward_audit_legacy_interval_union_seconds": forward_audit_union_seconds,
                "forward_audit_legacy_intervals_overlap": (
                    forward_audit_union_seconds != report.runtime_live_seconds
                ),
            },
            "financial": {
                "reconciliation_status": reconciliation.status.value,
                "invariant_failures": reconciliation.invariant_failures,
                "conflicts": reconciliation.conflicts,
                "account": account.model_dump(mode="python"),
                "affected_positions": affected,
                "cash_is_derived_from": "paper_accounts verified by paper_transactions balance chain",
                "position_projection_is_derived_from": "paper_positions verified by paper_transactions",
            },
        }
        output = Path("artifacts/phase9_5_1a/read_only_forensics.json")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(payload, default=_json, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return payload
    finally:
        await engine.dispose()


def main() -> int:
    print(json.dumps(asyncio.run(run()), default=_json, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
