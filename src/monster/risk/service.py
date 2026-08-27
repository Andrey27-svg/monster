from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Protocol
from uuid import uuid4

from monster.paper.models import OpenPaperOrder, PaperFill
from monster.paper.orderbook import FillStatus
from monster.paper.repository import PaperRepository
from monster.risk.exposure import build_exposure_snapshot
from monster.risk.models import (
    PolicyState,
    ReservationStatus,
    RiskAccountState,
    RiskAllocation,
    RiskControlledOpenRequest,
    RiskControlledOpenResult,
    RiskDecision,
    RiskDecisionStatus,
    RiskEvaluationContext,
    RiskPortfolioSnapshot,
    RiskRequest,
    RiskStatus,
)
from monster.risk.policy import RiskPolicy
from monster.risk.reasons import RiskReason


ZERO = Decimal("0")


class RiskEngineError(Exception):
    pass


class RiskReservationInProgressError(RiskEngineError):
    pass


class RiskAuthorizationError(RiskEngineError):
    """Raised when an execution/retry is not bound to its durable approval."""


def _same_request(left: RiskRequest, right: RiskRequest) -> bool:
    return left.model_dump(mode="json") == right.model_dump(mode="json")


def _validate_fill_authorization(decision: RiskDecision, fill: PaperFill) -> None:
    if decision.reservation_status is not ReservationStatus.RESERVED:
        raise RiskAuthorizationError("risk approval is not in RESERVED state")
    if decision.status is RiskDecisionStatus.REJECTED:
        raise RiskAuthorizationError("rejected risk decision cannot execute")
    command_matches = decision.paper_command_id == fill.command_id or (
        decision.paper_command_id is not None
        and (
            fill.command_id.endswith(f":{decision.paper_command_id}")
            or fill.command_id.endswith(
                hashlib.sha256(decision.paper_command_id.encode("utf-8")).hexdigest()[:32]
            )
        )
    )
    if not command_matches:
        raise RiskAuthorizationError("paper command does not match risk approval")
    if decision.symbol is not fill.symbol:
        raise RiskAuthorizationError("fill symbol does not match risk approval")
    if fill.action.value != "OPEN_LONG" or fill.position_id is None:
        raise RiskAuthorizationError("risk approval authorizes only a successful OPEN_LONG")
    if (
        fill.requested_notional_rub is None
        or fill.requested_notional_rub > decision.approved_notional_rub
    ):
        raise RiskAuthorizationError("paper execution exceeds approved notional")


class RiskPortfolioProvider(Protocol):
    async def snapshot(self) -> RiskPortfolioSnapshot: ...


class PaperOpenExecutor(Protocol):
    async def open_long(self, order: OpenPaperOrder) -> PaperFill: ...


@dataclass(frozen=True)
class ReservationResult:
    decision: RiskDecision
    is_new: bool


class RiskRepository(Protocol):
    async def ensure_state(
        self, portfolio: RiskPortfolioSnapshot, *, now: datetime
    ) -> RiskAccountState: ...

    async def context(
        self,
        portfolio: RiskPortfolioSnapshot,
        policy: RiskPolicy,
        *,
        now: datetime,
        observe: bool,
    ) -> RiskEvaluationContext: ...

    async def reserve(
        self,
        request: RiskRequest,
        portfolio: RiskPortfolioSnapshot,
        policy: RiskPolicy,
        *,
        now: datetime,
        paper_command_id: str,
    ) -> ReservationResult: ...

    async def get_by_intent(
        self, account_id: str, intent_id: str
    ) -> RiskDecision | None: ...

    async def list_decisions(self, account_id: str | None = None) -> list[RiskDecision]: ...

    async def finalize(self, decision_id: str, fill: PaperFill, *, now: datetime) -> RiskDecision: ...

    async def release(
        self, decision_id: str, reason: str, *, now: datetime
    ) -> RiskDecision: ...


class InMemoryRiskRepository:
    def __init__(self) -> None:
        self._states: dict[str, RiskAccountState] = {}
        self._decisions: dict[str, RiskDecision] = {}
        self._intent_index: dict[tuple[str, str], str] = {}
        self._requests: dict[tuple[str, str], RiskRequest] = {}
        self._lock = asyncio.Lock()

    async def ensure_state(
        self, portfolio: RiskPortfolioSnapshot, *, now: datetime
    ) -> RiskAccountState:
        async with self._lock:
            return self._state(portfolio, now=now, observe=True)

    async def context(
        self,
        portfolio: RiskPortfolioSnapshot,
        policy: RiskPolicy,
        *,
        now: datetime,
        observe: bool,
    ) -> RiskEvaluationContext:
        async with self._lock:
            return self._context(portfolio, policy, now=now, observe=observe)

    async def reserve(
        self,
        request: RiskRequest,
        portfolio: RiskPortfolioSnapshot,
        policy: RiskPolicy,
        *,
        now: datetime,
        paper_command_id: str,
    ) -> ReservationResult:
        async with self._lock:
            key = (portfolio.account_id, request.intent.intent_id)
            existing_id = self._intent_index.get(key)
            if existing_id is not None:
                if not _same_request(self._requests[key], request):
                    raise RiskAuthorizationError(
                        "intent_id was reused with a different risk request"
                    )
                return ReservationResult(self._decisions[existing_id], False)
            context = self._context(portfolio, policy, now=now, observe=True)
            assessment = policy.evaluate(request, context)
            decision = _make_decision(
                request,
                context,
                assessment,
                policy,
                now=now,
                paper_command_id=paper_command_id,
            )
            self._decisions[decision.risk_decision_id] = decision
            self._intent_index[key] = decision.risk_decision_id
            self._requests[key] = request
            return ReservationResult(decision, True)

    async def get_by_intent(
        self, account_id: str, intent_id: str
    ) -> RiskDecision | None:
        decision_id = self._intent_index.get((account_id, intent_id))
        return self._decisions.get(decision_id) if decision_id is not None else None

    async def list_decisions(self, account_id: str | None = None) -> list[RiskDecision]:
        values = list(self._decisions.values())
        if account_id is not None:
            values = [item for item in values if item.account_id == account_id]
        return sorted(values, key=lambda item: (item.created_at, item.risk_decision_id))

    async def finalize(self, decision_id: str, fill: PaperFill, *, now: datetime) -> RiskDecision:
        async with self._lock:
            decision = self._decisions[decision_id]
            if decision.reservation_status is ReservationStatus.EXECUTED:
                if (
                    decision.paper_command_id == fill.command_id
                    and decision.paper_transaction_id == fill.transaction_id
                ):
                    return decision
                raise RiskAuthorizationError("risk approval was already consumed")
            _validate_fill_authorization(decision, fill)
            updated = decision.model_copy(
                update={
                    "reservation_status": ReservationStatus.EXECUTED,
                    "paper_command_id": fill.command_id,
                    "paper_transaction_id": fill.transaction_id,
                    "position_id": fill.position_id,
                    "updated_at": now,
                }
            )
            self._decisions[decision_id] = updated
            return updated

    async def release(
        self, decision_id: str, reason: str, *, now: datetime
    ) -> RiskDecision:
        async with self._lock:
            decision = self._decisions[decision_id]
            if decision.reservation_status is ReservationStatus.RELEASED:
                return decision
            if decision.reservation_status is not ReservationStatus.RESERVED:
                raise RiskAuthorizationError("only RESERVED approval can be released")
            updated = decision.model_copy(
                update={
                    "reservation_status": ReservationStatus.RELEASED,
                    "failure_reason": reason[:200],
                    "reason_codes": tuple(
                        dict.fromkeys(
                            (*decision.reason_codes, RiskReason.EXECUTION_FAILED.value)
                        )
                    ),
                    "updated_at": now,
                }
            )
            self._decisions[decision_id] = updated
            return updated

    def _context(
        self,
        portfolio: RiskPortfolioSnapshot,
        policy: RiskPolicy,
        *,
        now: datetime,
        observe: bool,
    ) -> RiskEvaluationContext:
        state = self._state(portfolio, now=now, observe=observe)
        allocations = [
            RiskAllocation(
                risk_decision_id=item.risk_decision_id,
                thesis_id=item.thesis_id,
                symbol=item.symbol,
                approved_notional_rub=item.approved_notional_rub,
                approved_risk_rub=item.approved_risk_rub,
                reservation_status=item.reservation_status,
                position_id=item.position_id,
            )
            for item in self._decisions.values()
            if item.account_id == portfolio.account_id
            and item.reservation_status
            in {ReservationStatus.RESERVED, ReservationStatus.EXECUTED}
        ]
        exposure = build_exposure_snapshot(
            portfolio, allocations, policy.config.correlated_clusters
        )
        drawdown = max(ZERO, (state.high_water_mark - portfolio.equity) / state.high_water_mark)
        policy_state = policy.policy_state(
            drawdown_pct=drawdown,
            daily_net_pnl=portfolio.daily_net_pnl,
            risk_day_start_equity=state.risk_day_start_equity,
        )
        return RiskEvaluationContext(
            portfolio=portfolio,
            exposure=exposure,
            high_water_mark=state.high_water_mark,
            risk_day_start_equity=state.risk_day_start_equity,
            drawdown_pct=drawdown,
            policy_state=policy_state,
            evaluated_at=now,
        )

    def _state(
        self,
        portfolio: RiskPortfolioSnapshot,
        *,
        now: datetime,
        observe: bool,
    ) -> RiskAccountState:
        current = self._states.get(portfolio.account_id)
        if current is None:
            state = RiskAccountState(
                account_id=portfolio.account_id,
                high_water_mark=portfolio.equity,
                risk_day=now.date(),
                risk_day_start_equity=portfolio.equity,
                updated_at=now,
            )
        elif current.risk_day != now.date():
            state = current.model_copy(
                update={
                    "high_water_mark": max(current.high_water_mark, portfolio.equity),
                    "risk_day": now.date(),
                    "risk_day_start_equity": portfolio.equity,
                    "updated_at": now,
                }
            )
        else:
            state = current.model_copy(
                update={
                    "high_water_mark": max(current.high_water_mark, portfolio.equity),
                    "updated_at": now,
                }
            )
        if observe:
            self._states[portfolio.account_id] = state
        return state


class RiskService:
    def __init__(
        self,
        provider: RiskPortfolioProvider,
        repository: RiskRepository,
        policy: RiskPolicy,
        *,
        time_provider: Callable[[], datetime] | None = None,
    ) -> None:
        self._provider = provider
        self.repository = repository
        self.policy = policy
        self._time_provider = time_provider or (lambda: datetime.now(UTC))

    async def initialize(self) -> None:
        portfolio = await self._provider.snapshot()
        await self.repository.ensure_state(portfolio, now=self._now())

    async def evaluate(self, request: RiskRequest) -> RiskDecision:
        portfolio = await self._provider.snapshot()
        now = self._now()
        context = await self.repository.context(
            portfolio, self.policy, now=now, observe=False
        )
        assessment = self.policy.evaluate(request, context)
        return _make_decision(
            request,
            context,
            assessment,
            self.policy,
            now=now,
            paper_command_id=None,
            hypothetical=True,
        )

    async def reserve(
        self, request: RiskRequest, *, paper_command_id: str
    ) -> ReservationResult:
        portfolio = await self._provider.snapshot()
        return await self.repository.reserve(
            request,
            portfolio,
            self.policy,
            now=self._now(),
            paper_command_id=paper_command_id,
        )

    async def status(self) -> RiskStatus:
        portfolio = await self._provider.snapshot()
        now = self._now()
        context = await self.repository.context(
            portfolio, self.policy, now=now, observe=True
        )
        total_limit = portfolio.equity * self.policy.config.max_total_exposure_pct
        return RiskStatus(
            account_id=portfolio.account_id,
            policy_state=context.policy_state,
            equity=portfolio.equity,
            high_water_mark=context.high_water_mark,
            drawdown_pct=context.drawdown_pct,
            daily_net_pnl=portfolio.daily_net_pnl,
            total_exposure_rub=context.exposure.total_gross_exposure_rub,
            remaining_exposure_capacity_rub=max(
                ZERO, total_limit - context.exposure.total_gross_exposure_rub
            ),
            cash=portfolio.cash,
            open_positions=context.exposure.open_positions,
            active_thesis_exposures_rub=context.exposure.per_thesis_exposure_rub,
            active_symbol_exposures_rub=context.exposure.per_symbol_exposure_rub,
            active_cluster_exposures_rub=context.exposure.per_cluster_exposure_rub,
            unresolved_reservations=context.exposure.active_reservations,
            policy_version=self.policy.config.version,
            as_of=now,
        )

    def _now(self) -> datetime:
        return self._time_provider().astimezone(UTC)

    def now(self) -> datetime:
        """Return the policy clock (wall clock live, SimulationClock in replay)."""
        return self._now()


class RiskControlledPaperService:
    def __init__(
        self,
        risk: RiskService,
        executor: PaperOpenExecutor,
        paper_repository: PaperRepository,
    ) -> None:
        self._risk = risk
        self._executor = executor
        self._paper_repository = paper_repository

    async def open(self, request: RiskControlledOpenRequest) -> RiskControlledOpenResult:
        reservation = await self._risk.reserve(
            request.risk_request, paper_command_id=request.command_id
        )
        decision = reservation.decision
        if not reservation.is_new:
            if decision.reservation_status is ReservationStatus.EXECUTED:
                fill = (
                    await self._paper_repository.get_fill(decision.paper_command_id)
                    if decision.paper_command_id is not None
                    else None
                )
                return RiskControlledOpenResult(decision=decision, fill=fill)
            if decision.reservation_status is ReservationStatus.RESERVED:
                raise RiskReservationInProgressError("risk reservation is unresolved")
            return RiskControlledOpenResult(decision=decision)
        if decision.status is RiskDecisionStatus.REJECTED:
            return RiskControlledOpenResult(decision=decision)

        order = OpenPaperOrder(
            command_id=request.command_id,
            symbol=request.risk_request.intent.symbol,
            notional_rub=decision.approved_notional_rub,
            thesis_id=request.risk_request.intent.thesis_id,
        )
        try:
            fill = await self._executor.open_long(order)
        except Exception as exc:
            await self._risk.repository.release(
                decision.risk_decision_id,
                f"{type(exc).__name__}: {exc}",
                now=self._risk.now(),
            )
            raise
        if fill.fill_status == FillStatus.REJECTED.value or fill.position_id is None:
            released = await self._risk.repository.release(
                decision.risk_decision_id,
                "paper execution rejected",
                now=self._risk.now(),
            )
            return RiskControlledOpenResult(decision=released, fill=fill)
        finalized = await self._risk.repository.finalize(
            decision.risk_decision_id, fill, now=self._risk.now()
        )
        return RiskControlledOpenResult(decision=finalized, fill=fill)


def _make_decision(
    request: RiskRequest,
    context: RiskEvaluationContext,
    assessment,
    policy: RiskPolicy,
    *,
    now: datetime,
    paper_command_id: str | None,
    hypothetical: bool = False,
) -> RiskDecision:
    reservation_status = (
        ReservationStatus.HYPOTHETICAL
        if hypothetical
        else (
            ReservationStatus.REJECTED
            if assessment.status is RiskDecisionStatus.REJECTED
            else ReservationStatus.RESERVED
        )
    )
    return RiskDecision(
        **assessment.model_dump(),
        risk_decision_id=str(uuid4()),
        intent_id=request.intent.intent_id,
        thesis_id=request.intent.thesis_id,
        account_id=context.portfolio.account_id,
        symbol=request.intent.symbol,
        policy_version=policy.config.version,
        account_equity_at_decision=context.portfolio.equity,
        exposure_snapshot=context.exposure,
        reservation_status=reservation_status,
        paper_command_id=paper_command_id,
        created_at=now,
        updated_at=now,
    )
