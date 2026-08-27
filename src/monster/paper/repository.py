from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from collections.abc import Callable
from typing import Protocol
from uuid import uuid4

from monster.paper.errors import (
    InsufficientBalanceError,
    PaperValidationError,
    PositionNotFoundError,
)
from monster.paper.models import (
    ZERO,
    AccountState,
    CloseExecution,
    OpenExecution,
    PaperAction,
    PaperFill,
    PositionState,
    PositionStatus,
)
from monster.financial.decimal_policy import canonical_zero, require_accounting_quantity
from monster.paper.orderbook import FillStatus


class PaperRepository(Protocol):
    async def ensure_account(self, starting_balance: Decimal) -> AccountState: ...
    async def get_account(self) -> AccountState: ...
    async def list_positions(self) -> list[PositionState]: ...
    async def get_position(self, position_id: str) -> PositionState | None: ...
    async def get_fill(self, command_id: str) -> PaperFill | None: ...
    async def list_fills(self) -> list[PaperFill]: ...
    async def count_closed_positions(self) -> int: ...
    async def execute_open(self, execution: OpenExecution) -> PaperFill: ...
    async def execute_close(self, execution: CloseExecution) -> PaperFill: ...


class InMemoryPaperRepository:
    def __init__(
        self,
        *,
        account_id: str = "default",
        id_factory: Callable[[], str] | None = None,
        time_provider: Callable[[], datetime] | None = None,
    ) -> None:
        self._account_id = account_id
        self._id_factory = id_factory or (lambda: str(uuid4()))
        self._time_provider = time_provider or (lambda: datetime.now(UTC))
        self._account: AccountState | None = None
        self._positions: dict[str, PositionState] = {}
        self._fills: dict[str, PaperFill] = {}
        self._lock = asyncio.Lock()

    async def ensure_account(self, starting_balance: Decimal) -> AccountState:
        async with self._lock:
            if self._account is None:
                now = self._time_provider()
                self._account = AccountState(
                    account_id=self._account_id,
                    starting_balance=starting_balance,
                    cash_balance=starting_balance,
                    created_at=now,
                    updated_at=now,
                )
            return self._account

    async def get_account(self) -> AccountState:
        if self._account is None:
            raise PaperValidationError("paper account is not initialized")
        return self._account

    async def list_positions(self) -> list[PositionState]:
        return sorted(self._positions.values(), key=lambda item: item.opened_at)

    async def get_position(self, position_id: str) -> PositionState | None:
        return self._positions.get(position_id)

    async def get_fill(self, command_id: str) -> PaperFill | None:
        return self._fills.get(command_id)

    async def list_fills(self) -> list[PaperFill]:
        return sorted(
            self._fills.values(),
            key=lambda item: (item.timestamp, item.transaction_id),
        )

    async def count_closed_positions(self) -> int:
        return sum(item.status is PositionStatus.CLOSED for item in self._positions.values())

    async def execute_open(self, execution: OpenExecution) -> PaperFill:
        async with self._lock:
            try:
                execution_quantity = require_accounting_quantity(execution.quantity)
                filled_quantity = require_accounting_quantity(execution.filled_quantity)
            except ValueError as exc:
                raise PaperValidationError(str(exc)) from exc
            if execution_quantity != filled_quantity:
                raise PaperValidationError("execution quantity must equal filled quantity")
            existing = self._fills.get(execution.command_id)
            if existing is not None:
                return existing
            account = await self._account_unlocked()
            if execution.maximum_cash_required > account.cash_balance:
                raise InsufficientBalanceError("insufficient paper cash balance")
            rejected = execution.fill_status == FillStatus.REJECTED.value
            position_id = None if rejected else self._id_factory()
            debit = ZERO if rejected else execution.filled_notional_rub + execution.fee_rub
            balance_after = account.cash_balance - debit
            fill = PaperFill(
                transaction_id=self._id_factory(),
                command_id=execution.command_id,
                account_id=account.account_id,
                position_id=position_id,
                timestamp=execution.timestamp,
                action=PaperAction.OPEN_LONG,
                symbol=execution.symbol,
                market_price_usdt=execution.market_price_usdt,
                execution_price_usdt=execution.execution_price_usdt,
                rub_per_usdt=execution.rub_per_usdt,
                requested_notional_rub=execution.notional_rub,
                requested_fraction=None,
                spread_cost_rub=execution.spread_cost_rub,
                slippage_cost_rub=execution.slippage_cost_rub,
                fee_rub=execution.fee_rub,
                quantity=execution_quantity,
                balance_before=account.cash_balance,
                balance_after=balance_after,
                realized_pnl_rub=ZERO,
                execution_data_source=execution.execution_data_source,
                execution_snapshot_timestamp=execution.execution_snapshot_timestamp,
                best_bid=execution.best_bid,
                best_ask=execution.best_ask,
                spread=execution.spread,
                requested_quantity=execution.requested_quantity,
                filled_quantity=execution.filled_quantity,
                vwap=execution.vwap,
                worst_price=execution.worst_price,
                consumed_levels=execution.consumed_levels,
                bid_ask_spread_cost_rub=execution.bid_ask_spread_cost_rub,
                depth_slippage_cost_rub=execution.depth_slippage_cost_rub,
                adverse_buffer_cost_rub=execution.adverse_buffer_cost_rub,
                fill_status=execution.fill_status,
                unfilled_quantity=execution.unfilled_quantity,
                fallback_used=execution.fallback_used,
            )
            now = self._time_provider()
            self._account = account.model_copy(
                update={
                    "cash_balance": balance_after,
                    "total_fees": account.total_fees + execution.fee_rub,
                    "updated_at": now,
                }
            )
            if not rejected and position_id is not None:
                self._positions[position_id] = PositionState(
                    position_id=position_id,
                    account_id=account.account_id,
                    thesis_id=execution.thesis_id,
                    symbol=execution.symbol,
                    opened_at=execution.timestamp,
                    average_entry_price=execution.execution_price_usdt,
                    quantity=filled_quantity,
                    initial_notional=execution.filled_notional_rub,
                    current_notional=(
                        execution.execution_price_usdt
                        * filled_quantity
                        * execution.rub_per_usdt
                    ),
                    realized_pnl=ZERO,
                    fees_paid=execution.fee_rub,
                    status=PositionStatus.OPEN,
                )
            self._fills[execution.command_id] = fill
            return fill

    async def execute_close(self, execution: CloseExecution) -> PaperFill:
        async with self._lock:
            try:
                execution_quantity = require_accounting_quantity(execution.quantity)
                filled_quantity = require_accounting_quantity(execution.filled_quantity)
            except ValueError as exc:
                raise PaperValidationError(str(exc)) from exc
            if execution.fill_status != FillStatus.REJECTED.value and execution_quantity != filled_quantity:
                raise PaperValidationError("execution quantity must equal filled quantity")
            existing = self._fills.get(execution.command_id)
            if existing is not None:
                return existing
            account = await self._account_unlocked()
            position = self._positions.get(execution.position_id)
            if position is None or position.status is not PositionStatus.OPEN:
                raise PositionNotFoundError("open paper position not found")
            rejected = execution.fill_status == FillStatus.REJECTED.value
            if not rejected and (
                execution_quantity <= ZERO or execution_quantity > position.quantity
            ):
                raise PaperValidationError("close quantity exceeds open quantity")
            if rejected:
                fill = PaperFill(
                    transaction_id=self._id_factory(),
                    command_id=execution.command_id,
                    account_id=account.account_id,
                    position_id=position.position_id,
                    timestamp=execution.timestamp,
                    action=(PaperAction.CLOSE if execution.fraction == Decimal("1") else PaperAction.PARTIAL_CLOSE),
                    symbol=position.symbol,
                    market_price_usdt=execution.market_price_usdt,
                    execution_price_usdt=execution.execution_price_usdt,
                    rub_per_usdt=execution.rub_per_usdt,
                    requested_notional_rub=None,
                    requested_fraction=execution.fraction,
                    spread_cost_rub=ZERO,
                    slippage_cost_rub=ZERO,
                    fee_rub=ZERO,
                    quantity=ZERO,
                    balance_before=account.cash_balance,
                    balance_after=account.cash_balance,
                    realized_pnl_rub=ZERO,
                    execution_data_source=execution.execution_data_source,
                    execution_snapshot_timestamp=execution.execution_snapshot_timestamp,
                    best_bid=execution.best_bid,
                    best_ask=execution.best_ask,
                    spread=execution.spread,
                    requested_quantity=execution.requested_quantity,
                    filled_quantity=ZERO,
                    vwap=None,
                    worst_price=None,
                    consumed_levels=0,
                    bid_ask_spread_cost_rub=ZERO,
                    depth_slippage_cost_rub=ZERO,
                    adverse_buffer_cost_rub=ZERO,
                    fill_status=execution.fill_status,
                    unfilled_quantity=execution.unfilled_quantity,
                    fallback_used=execution.fallback_used,
                )
                self._fills[execution.command_id] = fill
                return fill
            gross_proceeds = (
                execution.execution_price_usdt
                * execution_quantity
                * execution.rub_per_usdt
            )
            cost_basis = (
                position.average_entry_price
                * execution_quantity
                * execution.rub_per_usdt
            )
            realized = gross_proceeds - cost_basis
            balance_after = account.cash_balance + gross_proceeds - execution.fee_rub
            remaining_quantity = canonical_zero(position.quantity - execution_quantity)
            is_closed = remaining_quantity == ZERO
            remaining_notional = (
                position.average_entry_price
                * remaining_quantity
                * execution.rub_per_usdt
            )
            updated_position = position.model_copy(
                update={
                    "quantity": remaining_quantity,
                    "current_notional": remaining_notional,
                    "realized_pnl": position.realized_pnl + realized,
                    "fees_paid": position.fees_paid + execution.fee_rub,
                    "status": PositionStatus.CLOSED if is_closed else PositionStatus.OPEN,
                    "closed_at": execution.timestamp if is_closed else None,
                }
            )
            action = PaperAction.CLOSE if is_closed else PaperAction.PARTIAL_CLOSE
            fill = PaperFill(
                transaction_id=self._id_factory(),
                command_id=execution.command_id,
                account_id=account.account_id,
                position_id=position.position_id,
                timestamp=execution.timestamp,
                action=action,
                symbol=position.symbol,
                market_price_usdt=execution.market_price_usdt,
                execution_price_usdt=execution.execution_price_usdt,
                rub_per_usdt=execution.rub_per_usdt,
                requested_notional_rub=None,
                requested_fraction=execution.fraction,
                spread_cost_rub=execution.spread_cost_rub,
                slippage_cost_rub=execution.slippage_cost_rub,
                fee_rub=execution.fee_rub,
                quantity=execution_quantity,
                balance_before=account.cash_balance,
                balance_after=balance_after,
                realized_pnl_rub=realized,
                execution_data_source=execution.execution_data_source,
                execution_snapshot_timestamp=execution.execution_snapshot_timestamp,
                best_bid=execution.best_bid,
                best_ask=execution.best_ask,
                spread=execution.spread,
                requested_quantity=execution.requested_quantity,
                filled_quantity=execution.filled_quantity,
                vwap=execution.vwap,
                worst_price=execution.worst_price,
                consumed_levels=execution.consumed_levels,
                bid_ask_spread_cost_rub=execution.bid_ask_spread_cost_rub,
                depth_slippage_cost_rub=execution.depth_slippage_cost_rub,
                adverse_buffer_cost_rub=execution.adverse_buffer_cost_rub,
                fill_status=execution.fill_status,
                unfilled_quantity=execution.unfilled_quantity,
                fallback_used=execution.fallback_used,
            )
            self._account = account.model_copy(
                update={
                    "cash_balance": balance_after,
                    "realized_pnl": account.realized_pnl + realized,
                    "total_fees": account.total_fees + execution.fee_rub,
                    "updated_at": self._time_provider(),
                }
            )
            self._positions[position.position_id] = updated_position
            self._fills[execution.command_id] = fill
            return fill

    async def _account_unlocked(self) -> AccountState:
        if self._account is None:
            raise PaperValidationError("paper account is not initialized")
        return self._account
