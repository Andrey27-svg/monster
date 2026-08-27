from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Callable

from monster.financial.decimal_policy import (
    QuantityNormalizationClass,
    canonical_zero,
    normalize_remaining_quantity,
)
from monster.financial.instrument_metadata import metadata_for
from monster.paper.models import AccountState, PaperAction, PaperFill, PositionState, PositionStatus
from monster.paper.repository import PaperRepository
from monster.risk.models import ReservationStatus, RiskDecision
from monster.risk.service import RiskRepository
from monster.runtime.models import (
    ReconciliationResult,
    ReconciliationStatus,
    RecoveryAction,
    RecoveryActionKind,
)
from monster.runtime.repository import RuntimeRepository


class ReconciliationEngine:
    """Reconcile from Paper ledger/fills and Risk approvals; never from heartbeat."""

    def __init__(
        self,
        runtime_repository: RuntimeRepository,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.runtime_repository = runtime_repository
        self.clock = clock or (lambda: datetime.now(UTC))

    async def reconcile(
        self,
        paper: PaperRepository,
        risk: RiskRepository,
        *,
        session_id: str,
        apply: bool = True,
    ) -> ReconciliationResult:
        started = self.clock()
        account = await paper.get_account()
        fills = await paper.list_fills()
        positions = await paper.list_positions()
        list_decisions = getattr(risk, "list_decisions", None)
        decisions: list[RiskDecision] = (
            await list_decisions(account.account_id) if list_decisions else []
        )
        invariant_failures = self._financial_invariants(account, fills, positions)
        actions, conflicts = self._risk_actions(decisions, fills)
        if invariant_failures:
            status = ReconciliationStatus.CORRUPTED
        elif conflicts:
            status = ReconciliationStatus.AMBIGUOUS
        elif actions:
            status = ReconciliationStatus.RECOVERABLE
        else:
            status = ReconciliationStatus.CONSISTENT

        if apply and status is ReconciliationStatus.RECOVERABLE:
            for action in actions:
                # The durable key makes a second reconciliation a no-op at the
                # audit boundary; Risk repository operations are idempotent too.
                inserted = await self.runtime_repository.append_recovery_event(
                    {
                        "event_key": action.event_key,
                        "session_id": session_id,
                        "event_type": action.action.value,
                        "status": "PLANNED",
                        "risk_decision_id": action.risk_decision_id,
                        "command_id": action.command_id,
                        "detail": {"reason": action.reason},
                        "created_at": self.clock(),
                    }
                )
                if not inserted:
                    continue
                if action.action is RecoveryActionKind.RELEASE_RESERVATION:
                    await risk.release(
                        action.risk_decision_id,
                        "hard-kill recovery: no atomic Paper fill exists",
                        now=self.clock(),
                    )
                else:
                    fill = next(item for item in fills if item.command_id == action.command_id)
                    await risk.finalize(action.risk_decision_id, fill, now=self.clock())
                await self.runtime_repository.append_recovery_event(
                    {
                        "event_key": action.event_key + ":APPLIED",
                        "session_id": session_id,
                        "event_type": action.action.value,
                        "status": "APPLIED",
                        "risk_decision_id": action.risk_decision_id,
                        "command_id": action.command_id,
                        "detail": {"reason": action.reason},
                        "created_at": self.clock(),
                    }
                )
            status = ReconciliationStatus.RECOVERED

        return ReconciliationResult(
            status=status,
            actions=tuple(actions),
            conflicts=tuple(conflicts),
            invariant_failures=tuple(invariant_failures),
            evidence={
                "account_id": account.account_id,
                "fill_count": len(fills),
                "position_count": len(positions),
                "risk_decision_count": len(decisions),
                "authoritative_sources": {
                    "cash_realized_pnl_fees": "paper_accounts verified by paper_transactions chain",
                    "fills": "paper_transactions",
                    "positions": "paper_positions verified by paper_transactions",
                    "reservations_approvals": "risk_decisions",
                    "audit": "append-only runtime_recovery_events",
                },
            },
            started_at=started,
            completed_at=self.clock(),
        )

    @staticmethod
    def _risk_actions(
        decisions: list[RiskDecision], fills: list[PaperFill]
    ) -> tuple[list[RecoveryAction], list[str]]:
        by_command = {item.command_id: item for item in fills}
        actions: list[RecoveryAction] = []
        conflicts: list[str] = []
        for decision in decisions:
            fill = by_command.get(decision.paper_command_id or "")
            status = decision.reservation_status
            if status is ReservationStatus.RESERVED:
                actions.append(
                    RecoveryAction(
                        action=(
                            RecoveryActionKind.FINALIZE_FROM_FILL
                            if fill is not None
                            else RecoveryActionKind.RELEASE_RESERVATION
                        ),
                        risk_decision_id=decision.risk_decision_id,
                        command_id=fill.command_id if fill else decision.paper_command_id,
                        reason=(
                            "matching atomic Paper fill proves execution"
                            if fill
                            else "absence of Paper fill proves execution did not commit"
                        ),
                    )
                )
            elif status is ReservationStatus.EXECUTED:
                if fill is None:
                    conflicts.append(f"executed_without_fill:{decision.risk_decision_id}")
                elif (
                    decision.paper_transaction_id != fill.transaction_id
                    or decision.position_id != fill.position_id
                ):
                    conflicts.append(f"executed_fill_mismatch:{decision.risk_decision_id}")
            elif status in {ReservationStatus.RELEASED, ReservationStatus.REJECTED} and fill is not None:
                conflicts.append(f"nonexecuted_with_fill:{decision.risk_decision_id}")
        return actions, conflicts

    @staticmethod
    def _financial_invariants(
        account: AccountState,
        fills: list[PaperFill],
        positions: list[PositionState],
    ) -> list[str]:
        failures: list[str] = []
        ordered = sorted(fills, key=lambda item: (item.timestamp, item.transaction_id))
        seen_commands: set[str] = set()
        seen_transactions: set[str] = set()
        for fill in ordered:
            if fill.command_id in seen_commands:
                failures.append(f"duplicate_command:{fill.command_id}")
            if fill.transaction_id in seen_transactions:
                failures.append(f"duplicate_transaction:{fill.transaction_id}")
            seen_commands.add(fill.command_id)
            seen_transactions.add(fill.transaction_id)
        # Event timestamps may come from a simulation clock and are not commit
        # order. Reconstruct the balance chain by its explicit before/after
        # evidence; rejected self-loop fills do not move cash.
        moving = [item for item in fills if item.balance_before != item.balance_after]
        expected_balance = account.starting_balance
        unused = {item.transaction_id: item for item in moving}
        while unused:
            candidates = [item for item in unused.values() if item.balance_before == expected_balance]
            if len(candidates) != 1:
                failures.append(f"balance_chain_ambiguous:{expected_balance}")
                break
            current = candidates[0]
            expected_balance = current.balance_after
            unused.pop(current.transaction_id)
        if expected_balance != account.cash_balance:
            failures.append("account_cash_mismatch")
        if sum((item.fee_rub for item in fills), Decimal("0")) != account.total_fees:
            failures.append("account_fee_mismatch")
        if sum((item.realized_pnl_rub for item in fills), Decimal("0")) != account.realized_pnl:
            failures.append("account_realized_pnl_mismatch")

        position_by_id = {item.position_id: item for item in positions}
        opening = {
            item.position_id: item
            for item in fills
            if item.action is PaperAction.OPEN_LONG and item.position_id is not None and item.fill_status != "REJECTED"
        }
        for position_id, fill in opening.items():
            position = position_by_id.get(position_id)
            if position is None:
                failures.append(f"missing_position:{position_id}")
                continue
            closes = [
                item for item in ordered
                if item.position_id == position_id
                and item.action in {PaperAction.CLOSE, PaperAction.PARTIAL_CLOSE}
                and item.fill_status != "REJECTED"
            ]
            normalization = normalize_remaining_quantity(
                entry_quantity=fill.quantity,
                exit_quantities=tuple(item.quantity for item in closes),
                metadata=metadata_for(position.symbol),
                full_close_expected=bool(
                    closes and closes[-1].action is PaperAction.CLOSE
                ),
                reference_price_usdt=position.average_entry_price,
                rub_per_usdt=fill.rub_per_usdt,
            )
            if normalization.classification in {
                QuantityNormalizationClass.INVALID_NEGATIVE_REMAINDER,
                QuantityNormalizationClass.INVALID_OFF_STEP_QUANTITY,
                QuantityNormalizationClass.UNKNOWN_METADATA,
            }:
                failures.append(
                    f"position_quantity_{normalization.classification.value.lower()}:{position_id}"
                )
                remaining = normalization.residual
            else:
                remaining = normalization.normalized_quantity
                assert remaining is not None
            realized = sum((item.realized_pnl_rub for item in closes), Decimal("0"))
            fees = fill.fee_rub + sum((item.fee_rub for item in closes), Decimal("0"))
            expected_status = PositionStatus.CLOSED if remaining == 0 else PositionStatus.OPEN
            expected_notional = position.average_entry_price * remaining * fill.rub_per_usdt
            if remaining < 0 or canonical_zero(position.quantity) != canonical_zero(remaining):
                failures.append(f"position_quantity:{position_id}")
            if position.status is not expected_status:
                failures.append(f"position_status:{position_id}")
            if position.realized_pnl != realized:
                failures.append(f"position_realized_pnl:{position_id}")
            if position.fees_paid != fees:
                failures.append(f"position_fees:{position_id}")
            if position.current_notional != expected_notional:
                failures.append(f"position_notional:{position_id}")
        for position_id in position_by_id.keys() - opening.keys():
            failures.append(f"invented_position:{position_id}")
        return failures
