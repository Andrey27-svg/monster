from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from monster.market.models import Symbol
from monster.paper.models import PaperFill, PositionStatus
from monster.risk.exposure import build_exposure_snapshot
from monster.risk.models import (
    ExposureSnapshot,
    PolicyState,
    ReservationStatus,
    RiskAccountState,
    RiskAllocation,
    RiskAssessment,
    RiskDecision,
    RiskDecisionStatus,
    RiskEvaluationContext,
    RiskPortfolioSnapshot,
    RiskRequest,
)
from monster.risk.policy import RiskPolicy
from monster.risk.reasons import RiskReason
from monster.risk.service import (
    ReservationResult,
    RiskAuthorizationError,
    _make_decision,
    _validate_fill_authorization,
)
from monster.storage.models import (
    PaperAccountRow,
    PaperPositionRow,
    RiskAccountStateRow,
    RiskDecisionRow,
)


ZERO = Decimal("0")


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _decision(row: RiskDecisionRow) -> RiskDecision:
    return RiskDecision(
        risk_decision_id=row.risk_decision_id,
        intent_id=row.intent_id,
        thesis_id=row.thesis_id,
        account_id=row.account_id,
        symbol=Symbol(row.symbol),
        status=RiskDecisionStatus(row.decision_status),
        requested_notional_rub=row.requested_notional_rub,
        approved_notional_rub=row.approved_notional_rub,
        allowed_loss_rub=row.allowed_loss_rub,
        approved_risk_rub=row.approved_risk_rub,
        calculated_position_size=row.calculated_position_size,
        reason_codes=tuple(row.reason_codes),
        violated_limits=tuple(row.violated_limits),
        policy_state=PolicyState(row.policy_state),
        policy_version=row.policy_version,
        account_equity_at_decision=row.account_equity_at_decision,
        exposure_snapshot=ExposureSnapshot.model_validate(row.exposure_snapshot),
        reservation_status=ReservationStatus(row.reservation_status),
        paper_command_id=row.paper_command_id,
        paper_transaction_id=row.paper_transaction_id,
        position_id=row.position_id,
        failure_reason=row.failure_reason,
        created_at=_utc(row.created_at),
        updated_at=_utc(row.updated_at),
    )


class SQLAlchemyRiskRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def ensure_state(
        self, portfolio: RiskPortfolioSnapshot, *, now: datetime
    ) -> RiskAccountState:
        async with self._sessions() as session, session.begin():
            row = await self._locked_state(session, portfolio, now=now)
            return self._state_model(row)

    async def context(
        self,
        portfolio: RiskPortfolioSnapshot,
        policy: RiskPolicy,
        *,
        now: datetime,
        observe: bool,
    ) -> RiskEvaluationContext:
        async with self._sessions() as session, session.begin():
            row = await self._locked_state(session, portfolio, now=now)
            return await self._context_in_session(
                session, row, portfolio, policy, now=now, observe=observe
            )

    async def reserve(
        self,
        request: RiskRequest,
        portfolio: RiskPortfolioSnapshot,
        policy: RiskPolicy,
        *,
        now: datetime,
        paper_command_id: str,
    ) -> ReservationResult:
        async with self._sessions() as session, session.begin():
            state = await self._locked_state(session, portfolio, now=now)
            existing = await session.scalar(
                select(RiskDecisionRow).where(
                    RiskDecisionRow.account_id == portfolio.account_id,
                    RiskDecisionRow.intent_id == request.intent.intent_id,
                )
            )
            if existing is not None:
                if not self._row_matches_request(existing, request):
                    raise RiskAuthorizationError(
                        "intent_id was reused with a different risk request"
                    )
                return ReservationResult(_decision(existing), False)
            snapshot_matches = await self._lock_and_validate_paper_state(
                session, portfolio
            )
            context = await self._context_in_session(
                session, state, portfolio, policy, now=now, observe=True
            )
            if snapshot_matches:
                assessment = policy.evaluate(request, context)
            else:
                assessment = RiskAssessment(
                    status=RiskDecisionStatus.REJECTED,
                    requested_notional_rub=request.requested_notional_rub,
                    approved_notional_rub=ZERO,
                    allowed_loss_rub=ZERO,
                    approved_risk_rub=ZERO,
                    calculated_position_size=ZERO,
                    reason_codes=(RiskReason.STALE_PORTFOLIO_DURING_RESERVATION.value,),
                    violated_limits=(RiskReason.STALE_PORTFOLIO_DURING_RESERVATION.value,),
                    policy_state=context.policy_state,
                )
            decision = _make_decision(
                request,
                context,
                assessment,
                policy,
                now=now,
                paper_command_id=paper_command_id,
            )
            session.add(self._row(request, decision))
            await session.flush()
            return ReservationResult(decision, True)

    async def get_by_intent(
        self, account_id: str, intent_id: str
    ) -> RiskDecision | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(RiskDecisionRow).where(
                    RiskDecisionRow.account_id == account_id,
                    RiskDecisionRow.intent_id == intent_id,
                )
            )
        return _decision(row) if row is not None else None

    async def list_decisions(self, account_id: str | None = None) -> list[RiskDecision]:
        query = select(RiskDecisionRow)
        if account_id is not None:
            query = query.where(RiskDecisionRow.account_id == account_id)
        query = query.order_by(RiskDecisionRow.created_at, RiskDecisionRow.risk_decision_id)
        async with self._sessions() as session:
            rows = (await session.scalars(query)).all()
        return [_decision(row) for row in rows]

    async def finalize(self, decision_id: str, fill: PaperFill, *, now: datetime) -> RiskDecision:
        async with self._sessions() as session, session.begin():
            row = await session.scalar(
                select(RiskDecisionRow)
                .where(RiskDecisionRow.risk_decision_id == decision_id)
                .with_for_update()
            )
            if row is None:
                raise ValueError("risk decision not found")
            current = _decision(row)
            if current.reservation_status is ReservationStatus.EXECUTED:
                if (
                    current.paper_command_id == fill.command_id
                    and current.paper_transaction_id == fill.transaction_id
                ):
                    return current
                raise RiskAuthorizationError("risk approval was already consumed")
            _validate_fill_authorization(current, fill)
            row.reservation_status = ReservationStatus.EXECUTED.value
            row.paper_command_id = fill.command_id
            row.paper_transaction_id = fill.transaction_id
            row.position_id = fill.position_id
            row.updated_at = now
            await session.flush()
            return _decision(row)

    async def release(
        self, decision_id: str, reason: str, *, now: datetime
    ) -> RiskDecision:
        async with self._sessions() as session, session.begin():
            row = await session.scalar(
                select(RiskDecisionRow)
                .where(RiskDecisionRow.risk_decision_id == decision_id)
                .with_for_update()
            )
            if row is None:
                raise ValueError("risk decision not found")
            current = _decision(row)
            if current.reservation_status is ReservationStatus.RELEASED:
                return current
            if current.reservation_status is not ReservationStatus.RESERVED:
                raise RiskAuthorizationError("only RESERVED approval can be released")
            row.reservation_status = ReservationStatus.RELEASED.value
            row.failure_reason = reason[:200]
            row.reason_codes = list(
                dict.fromkeys((*row.reason_codes, RiskReason.EXECUTION_FAILED.value))
            )
            row.updated_at = now
            await session.flush()
            return _decision(row)

    async def _context_in_session(
        self,
        session: AsyncSession,
        state: RiskAccountStateRow,
        portfolio: RiskPortfolioSnapshot,
        policy: RiskPolicy,
        *,
        now: datetime,
        observe: bool,
    ) -> RiskEvaluationContext:
        if state.risk_day != now.date():
            high_water = max(state.high_water_mark, portfolio.equity)
            day_start = portfolio.equity
            if observe:
                state.risk_day = now.date()
                state.high_water_mark = high_water
                state.risk_day_start_equity = day_start
        else:
            high_water = max(state.high_water_mark, portfolio.equity)
            day_start = state.risk_day_start_equity
            if observe:
                state.high_water_mark = high_water
        if observe:
            state.updated_at = now
        rows = (
            await session.scalars(
                select(RiskDecisionRow).where(
                    RiskDecisionRow.account_id == portfolio.account_id,
                    RiskDecisionRow.reservation_status.in_(
                        [ReservationStatus.RESERVED.value, ReservationStatus.EXECUTED.value]
                    ),
                )
            )
        ).all()
        allocations = [
            RiskAllocation(
                risk_decision_id=row.risk_decision_id,
                thesis_id=row.thesis_id,
                symbol=Symbol(row.symbol),
                approved_notional_rub=row.approved_notional_rub,
                approved_risk_rub=row.approved_risk_rub,
                reservation_status=ReservationStatus(row.reservation_status),
                position_id=row.position_id,
            )
            for row in rows
        ]
        exposure = build_exposure_snapshot(
            portfolio, allocations, policy.config.correlated_clusters
        )
        drawdown = max(ZERO, (high_water - portfolio.equity) / high_water)
        policy_state = policy.policy_state(
            drawdown_pct=drawdown,
            daily_net_pnl=portfolio.daily_net_pnl,
            risk_day_start_equity=day_start,
        )
        return RiskEvaluationContext(
            portfolio=portfolio,
            exposure=exposure,
            high_water_mark=high_water,
            risk_day_start_equity=day_start,
            drawdown_pct=drawdown,
            policy_state=policy_state,
            evaluated_at=now,
        )

    async def _locked_state(
        self,
        session: AsyncSession,
        portfolio: RiskPortfolioSnapshot,
        *,
        now: datetime,
    ) -> RiskAccountStateRow:
        row = await session.scalar(
            select(RiskAccountStateRow)
            .where(RiskAccountStateRow.account_id == portfolio.account_id)
            .with_for_update()
        )
        if row is None:
            row = RiskAccountStateRow(
                account_id=portfolio.account_id,
                high_water_mark=portfolio.equity,
                risk_day=now.date(),
                risk_day_start_equity=portfolio.equity,
                updated_at=now,
            )
            session.add(row)
            await session.flush()
        return row

    @staticmethod
    async def _lock_and_validate_paper_state(
        session: AsyncSession, portfolio: RiskPortfolioSnapshot
    ) -> bool:
        account = await session.scalar(
            select(PaperAccountRow)
            .where(PaperAccountRow.account_id == portfolio.account_id)
            .with_for_update()
        )
        if account is None:
            return False
        if (
            account.cash_balance != portfolio.cash
            or account.realized_pnl != portfolio.realized_pnl
            or account.total_fees != portfolio.total_fees
        ):
            return False
        rows = (
            await session.scalars(
                select(PaperPositionRow)
                .where(
                    PaperPositionRow.account_id == portfolio.account_id,
                    PaperPositionRow.status == PositionStatus.OPEN.value,
                )
                .with_for_update()
            )
        ).all()
        expected = {
            item.position_id: (item.symbol.value, item.quantity)
            for item in portfolio.positions
        }
        actual = {row.position_id: (row.symbol, row.quantity) for row in rows}
        return actual == expected

    @staticmethod
    def _row_matches_request(row: RiskDecisionRow, request: RiskRequest) -> bool:
        intent = request.intent
        return (
            row.intent_id == intent.intent_id
            and row.thesis_id == intent.thesis_id
            and row.symbol == intent.symbol.value
            and row.direction == intent.direction.value
            and row.requested_action == intent.requested_action.value
            and row.entry_reference_price == intent.entry_reference_price
            and row.stop_price == intent.stop_price
            and row.target_price == intent.target_price
            and row.confidence == intent.confidence
            and row.horizon == intent.horizon
            and _utc(row.intent_created_at) == intent.created_at
            and row.requested_notional_rub == request.requested_notional_rub
        )

    @staticmethod
    def _state_model(row: RiskAccountStateRow) -> RiskAccountState:
        return RiskAccountState(
            account_id=row.account_id,
            high_water_mark=row.high_water_mark,
            risk_day=row.risk_day,
            risk_day_start_equity=row.risk_day_start_equity,
            updated_at=_utc(row.updated_at),
        )

    @staticmethod
    def _row(request: RiskRequest, decision: RiskDecision) -> RiskDecisionRow:
        intent = request.intent
        return RiskDecisionRow(
            risk_decision_id=decision.risk_decision_id,
            intent_id=intent.intent_id,
            thesis_id=intent.thesis_id,
            account_id=decision.account_id,
            symbol=intent.symbol.value,
            direction=intent.direction.value,
            requested_action=intent.requested_action.value,
            entry_reference_price=intent.entry_reference_price,
            stop_price=intent.stop_price,
            target_price=intent.target_price,
            confidence=intent.confidence,
            horizon=intent.horizon,
            intent_created_at=intent.created_at,
            decision_status=decision.status.value,
            reservation_status=decision.reservation_status.value,
            requested_notional_rub=decision.requested_notional_rub,
            approved_notional_rub=decision.approved_notional_rub,
            allowed_loss_rub=decision.allowed_loss_rub,
            approved_risk_rub=decision.approved_risk_rub,
            calculated_position_size=decision.calculated_position_size,
            reason_codes=list(decision.reason_codes),
            violated_limits=list(decision.violated_limits),
            policy_state=decision.policy_state.value,
            policy_version=decision.policy_version,
            account_equity_at_decision=decision.account_equity_at_decision,
            exposure_snapshot=decision.exposure_snapshot.model_dump(mode="json"),
            paper_command_id=decision.paper_command_id,
            paper_transaction_id=decision.paper_transaction_id,
            position_id=decision.position_id,
            failure_reason=decision.failure_reason,
            created_at=decision.created_at,
            updated_at=decision.updated_at,
        )
