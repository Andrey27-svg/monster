from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from monster.observability.models import FunnelDecisionEvent
from monster.storage.models import DecisionAuditOutcomeRow, DecisionAuditRow


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class SQLAlchemyFunnelEventRepository:
    """Column-only reader; compact payloads are deliberately not decompressed."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def list_events(
        self,
        account_id: str,
        *,
        start_at: datetime,
        end_at: datetime,
    ) -> tuple[FunnelDecisionEvent, ...]:
        statement = (
            select(
                DecisionAuditRow.as_of,
                DecisionAuditRow.symbol,
                DecisionAuditRow.action,
                DecisionAuditRow.confidence,
                DecisionAuditRow.reason_codes,
                DecisionAuditRow.execution_status,
                DecisionAuditRow.paper_transaction_id,
                DecisionAuditRow.risk_status,
                DecisionAuditRow.updated_at,
                DecisionAuditOutcomeRow.risk_status,
                DecisionAuditOutcomeRow.execution_status,
                DecisionAuditOutcomeRow.paper_transaction_id,
                DecisionAuditOutcomeRow.created_at,
            )
            .outerjoin(
                DecisionAuditOutcomeRow,
                (DecisionAuditOutcomeRow.decision_id == DecisionAuditRow.decision_id)
                & (DecisionAuditOutcomeRow.account_id == DecisionAuditRow.account_id),
            )
            .where(
                DecisionAuditRow.account_id == account_id,
                DecisionAuditRow.as_of >= start_at,
                DecisionAuditRow.as_of <= end_at,
            )
            .order_by(DecisionAuditRow.as_of, DecisionAuditRow.symbol)
        )
        async with self._sessions() as session:
            rows = (await session.execute(statement)).all()
        return tuple(
            FunnelDecisionEvent(
                timestamp=_utc(row[0]),
                symbol=row[1],
                action=row[2],
                confidence=row[3],
                reason_codes=tuple(row[4] or ()),
                execution_status=row[10] or row[5],
                paper_transaction_id=row[11] or row[6],
                risk_status=row[9] or row[7],
                outcome_at=_utc(row[12] or row[8]) if (row[9] or row[7]) else None,
            )
            for row in rows
        )
