from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Protocol

from monster.decision.adapters import decision_to_thesis, decision_to_trade_intent
from monster.decision.models import (
    DecisionAction,
    DecisionContext,
    DecisionExecutionResult,
)
from monster.decision.policy import BaselineDecisionPolicy
from monster.decision.repository import DecisionRepository
from monster.paper.models import ClosePaperOrder, PaperFill
from monster.risk.models import (
    RiskControlledOpenRequest,
    RiskDecisionStatus,
    RiskRequest,
)
from monster.risk.service import RiskControlledPaperService, RiskService


class PaperCloseExecutor(Protocol):
    async def close(self, order: ClosePaperOrder) -> PaperFill: ...


class DecisionExecutionService:
    """The only automated bridge: Decision -> Risk -> paper execution."""

    def __init__(
        self,
        policy: BaselineDecisionPolicy,
        repository: DecisionRepository,
        risk: RiskService,
        controlled_open: RiskControlledPaperService,
        close_executor: PaperCloseExecutor,
        *,
        account_id: str,
        requested_open_notional_rub: Decimal,
        rub_per_usdt: Decimal,
    ) -> None:
        self.policy = policy
        self.repository = repository
        self.risk = risk
        self.controlled_open = controlled_open
        self.close_executor = close_executor
        self.account_id = account_id
        self.requested_open_notional_rub = requested_open_notional_rub
        self.rub_per_usdt = rub_per_usdt

    async def process(self, context: DecisionContext) -> DecisionExecutionResult:
        decision = self.policy.decide(context)
        saved = await self.repository.save(
            self.account_id,
            decision,
            decision_to_thesis(decision),
        )
        if not saved.is_new:
            record = saved.record
            return DecisionExecutionResult(
                decision=record.decision,
                duplicate=True,
                audit_record=record,
                execution_status=record.execution_status,
                execution_error=record.execution_error,
            )
        if not decision.action.executable:
            return DecisionExecutionResult(
                decision=decision,
                audit_record=saved.record,
                execution_status="NOT_EXECUTABLE",
            )
        try:
            if decision.action is DecisionAction.OPEN_LONG:
                return await self._open(decision, context.as_of)
            return await self._close(decision, context)
        except Exception as exc:
            record = await self.repository.record_outcome(
                self.account_id,
                decision.decision_id,
                risk_decision_id=None,
                risk_status=None,
                approved_notional_rub=None,
                paper_transaction_id=None,
                position_id=(
                    context.position.position_id if context.position is not None else None
                ),
                execution_status="EXECUTION_FAILED",
                execution_error=f"{type(exc).__name__}: {exc}"[:500],
                updated_at=context.as_of,
            )
            return DecisionExecutionResult(
                decision=decision,
                audit_record=record,
                execution_status="EXECUTION_FAILED",
                execution_error=f"{type(exc).__name__}: {exc}",
            )

    async def _open(
        self, decision, updated_at: datetime
    ) -> DecisionExecutionResult:
        intent = decision_to_trade_intent(decision)
        assert intent is not None
        controlled = await self.controlled_open.open(
            RiskControlledOpenRequest(
                command_id=decision.decision_id,
                risk_request=RiskRequest(
                    intent=intent,
                    requested_notional_rub=self.requested_open_notional_rub,
                    rub_per_usdt=self.rub_per_usdt,
                ),
            )
        )
        risk_decision = controlled.decision
        status = (
            "RISK_REJECTED"
            if risk_decision.status is RiskDecisionStatus.REJECTED
            else ("EXECUTED" if controlled.fill is not None else "NOT_FILLED")
        )
        record = await self.repository.record_outcome(
            self.account_id,
            decision.decision_id,
            risk_decision_id=risk_decision.risk_decision_id,
            risk_status=risk_decision.status.value,
            approved_notional_rub=risk_decision.approved_notional_rub,
            paper_transaction_id=(
                controlled.fill.transaction_id if controlled.fill is not None else None
            ),
            position_id=(controlled.fill.position_id if controlled.fill is not None else None),
            execution_status=status,
            execution_error=None,
            updated_at=updated_at,
        )
        return DecisionExecutionResult(
            decision=decision,
            risk_decision=risk_decision,
            fill=controlled.fill,
            audit_record=record,
            execution_status=status,
        )

    async def _close(
        self, decision, context: DecisionContext
    ) -> DecisionExecutionResult:
        position = context.position
        if position is None:
            raise ValueError("exit decision has no open position")
        intent = decision_to_trade_intent(decision, position=position)
        assert intent is not None
        risk_decision = await self.risk.evaluate(
            RiskRequest(
                intent=intent,
                requested_notional_rub=max(
                    Decimal("0.00000001"), position.current_notional_rub
                ),
                rub_per_usdt=self.rub_per_usdt,
            )
        )
        if risk_decision.status is RiskDecisionStatus.REJECTED:
            status = "RISK_REJECTED"
            fill = None
        else:
            fraction = (
                self.policy.config.partial_close_fraction
                if decision.action is DecisionAction.PARTIAL_CLOSE
                else Decimal("1")
            )
            fill = await self.close_executor.close(
                ClosePaperOrder(
                    command_id=decision.decision_id,
                    position_id=position.position_id,
                    fraction=fraction,
                )
            )
            status = "EXECUTED" if fill.position_id is not None else "NOT_FILLED"
        record = await self.repository.record_outcome(
            self.account_id,
            decision.decision_id,
            risk_decision_id=risk_decision.risk_decision_id,
            risk_status=risk_decision.status.value,
            approved_notional_rub=risk_decision.approved_notional_rub,
            paper_transaction_id=fill.transaction_id if fill is not None else None,
            position_id=position.position_id,
            execution_status=status,
            execution_error=None,
            updated_at=context.as_of,
        )
        return DecisionExecutionResult(
            decision=decision,
            risk_decision=risk_decision,
            fill=fill,
            audit_record=record,
            execution_status=status,
        )
