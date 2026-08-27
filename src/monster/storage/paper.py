from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from monster.financial.decimal_policy import canonical_zero, require_accounting_quantity
from monster.market.models import Symbol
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
from monster.storage.models import PaperAccountRow, PaperPositionRow, PaperTransactionRow
from monster.paper.orderbook import FillStatus


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _account(row: PaperAccountRow) -> AccountState:
    return AccountState(
        account_id=row.account_id,
        currency=row.currency,
        starting_balance=row.starting_balance,
        cash_balance=row.cash_balance,
        reserved_balance=row.reserved_balance,
        realized_pnl=row.realized_pnl,
        total_fees=row.total_fees,
        created_at=_utc(row.created_at),
        updated_at=_utc(row.updated_at),
    )


def _position(row: PaperPositionRow) -> PositionState:
    return PositionState(
        position_id=row.position_id,
        account_id=row.account_id,
        thesis_id=row.thesis_id,
        symbol=Symbol(row.symbol),
        opened_at=_utc(row.opened_at),
        average_entry_price=row.average_entry_price,
        quantity=canonical_zero(row.quantity),
        initial_notional=row.initial_notional,
        current_notional=row.current_notional,
        realized_pnl=row.realized_pnl,
        fees_paid=row.fees_paid,
        status=PositionStatus(row.status),
        closed_at=_utc(row.closed_at) if row.closed_at is not None else None,
    )


def _fill(row: PaperTransactionRow) -> PaperFill:
    return PaperFill(
        transaction_id=row.transaction_id,
        command_id=row.command_id,
        account_id=row.account_id,
        position_id=row.position_id,
        timestamp=_utc(row.timestamp),
        action=PaperAction(row.action),
        symbol=Symbol(row.symbol),
        market_price_usdt=row.market_price_usdt,
        execution_price_usdt=row.execution_price_usdt,
        rub_per_usdt=row.rub_per_usdt,
        requested_notional_rub=row.requested_notional_rub,
        requested_fraction=row.requested_fraction,
        spread_cost_rub=row.spread_cost_rub,
        slippage_cost_rub=row.slippage_cost_rub,
        fee_rub=row.fee_rub,
        quantity=row.quantity,
        balance_before=row.balance_before,
        balance_after=row.balance_after,
        realized_pnl_rub=row.realized_pnl_rub,
        execution_data_source=row.execution_data_source,
        execution_snapshot_timestamp=(
            _utc(row.execution_snapshot_timestamp)
            if row.execution_snapshot_timestamp is not None
            else None
        ),
        best_bid=row.best_bid,
        best_ask=row.best_ask,
        spread=row.spread,
        requested_quantity=row.requested_quantity,
        filled_quantity=row.filled_quantity,
        vwap=row.vwap,
        worst_price=row.worst_price,
        consumed_levels=row.consumed_levels,
        bid_ask_spread_cost_rub=row.bid_ask_spread_cost_rub,
        depth_slippage_cost_rub=row.depth_slippage_cost_rub,
        adverse_buffer_cost_rub=row.adverse_buffer_cost_rub,
        fill_status=row.fill_status,
        unfilled_quantity=row.unfilled_quantity,
        fallback_used=row.fallback_used,
    )


def _execution_audit(execution: OpenExecution | CloseExecution) -> dict[str, object]:
    return {
        "execution_data_source": execution.execution_data_source,
        "execution_snapshot_timestamp": execution.execution_snapshot_timestamp,
        "best_bid": execution.best_bid,
        "best_ask": execution.best_ask,
        "spread": execution.spread,
        "requested_quantity": execution.requested_quantity,
        "filled_quantity": execution.filled_quantity,
        "vwap": execution.vwap,
        "worst_price": execution.worst_price,
        "consumed_levels": execution.consumed_levels,
        "bid_ask_spread_cost_rub": execution.bid_ask_spread_cost_rub,
        "depth_slippage_cost_rub": execution.depth_slippage_cost_rub,
        "adverse_buffer_cost_rub": execution.adverse_buffer_cost_rub,
        "fill_status": execution.fill_status,
        "unfilled_quantity": execution.unfilled_quantity,
        "fallback_used": execution.fallback_used,
    }


class SQLAlchemyPaperRepository:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        *,
        account_id: str = "default",
    ) -> None:
        self._sessions = sessions
        self._account_id = account_id

    async def ensure_account(self, starting_balance: Decimal) -> AccountState:
        async with self._sessions() as session, session.begin():
            row = await session.get(PaperAccountRow, self._account_id)
            if row is None:
                row = PaperAccountRow(
                    account_id=self._account_id,
                    currency="RUB",
                    starting_balance=starting_balance,
                    cash_balance=starting_balance,
                    reserved_balance=ZERO,
                    realized_pnl=ZERO,
                    total_fees=ZERO,
                )
                session.add(row)
                await session.flush()
                await session.refresh(row)
            return _account(row)

    async def get_account(self) -> AccountState:
        async with self._sessions() as session:
            row = await session.get(PaperAccountRow, self._account_id)
            if row is None:
                raise PaperValidationError("paper account is not initialized")
            return _account(row)

    async def list_positions(self) -> list[PositionState]:
        query = (
            select(PaperPositionRow)
            .where(PaperPositionRow.account_id == self._account_id)
            .order_by(PaperPositionRow.opened_at, PaperPositionRow.position_id)
        )
        async with self._sessions() as session:
            return [_position(row) for row in (await session.scalars(query)).all()]

    async def get_position(self, position_id: str) -> PositionState | None:
        async with self._sessions() as session:
            row = await session.get(PaperPositionRow, position_id)
            return _position(row) if row is not None and row.account_id == self._account_id else None

    async def get_fill(self, command_id: str) -> PaperFill | None:
        async with self._sessions() as session:
            row = await self._existing_fill(session, command_id)
            return _fill(row) if row is not None else None

    async def list_fills(self) -> list[PaperFill]:
        query = (
            select(PaperTransactionRow)
            .where(PaperTransactionRow.account_id == self._account_id)
            .order_by(PaperTransactionRow.timestamp, PaperTransactionRow.transaction_id)
        )
        async with self._sessions() as session:
            return [_fill(row) for row in (await session.scalars(query)).all()]

    async def count_closed_positions(self) -> int:
        query = select(func.count()).select_from(PaperPositionRow).where(
            PaperPositionRow.account_id == self._account_id,
            PaperPositionRow.status == PositionStatus.CLOSED.value,
        )
        async with self._sessions() as session:
            return int((await session.scalar(query)) or 0)

    async def execute_open(self, execution: OpenExecution) -> PaperFill:
        async with self._sessions() as session, session.begin():
            try:
                execution_quantity = require_accounting_quantity(execution.quantity)
                filled_quantity = require_accounting_quantity(execution.filled_quantity)
            except ValueError as exc:
                raise PaperValidationError(str(exc)) from exc
            if execution_quantity != filled_quantity:
                raise PaperValidationError("execution quantity must equal filled quantity")
            account = await self._locked_account(session)
            existing = await self._existing_fill(session, execution.command_id)
            if existing is not None:
                return _fill(existing)
            if execution.maximum_cash_required > account.cash_balance:
                raise InsufficientBalanceError("insufficient paper cash balance")
            balance_before = account.cash_balance
            rejected = execution.fill_status == FillStatus.REJECTED.value
            position = None
            if not rejected:
                account.cash_balance -= execution.filled_notional_rub + execution.fee_rub
                account.total_fees += execution.fee_rub
                position = PaperPositionRow(
                    position_id=str(uuid4()),
                    account_id=account.account_id,
                    thesis_id=execution.thesis_id,
                    symbol=execution.symbol.value,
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
                    status=PositionStatus.OPEN.value,
                    closed_at=None,
                )
                session.add(position)
            transaction = PaperTransactionRow(
                transaction_id=str(uuid4()),
                command_id=execution.command_id,
                account_id=account.account_id,
                position_id=position.position_id if position is not None else None,
                timestamp=execution.timestamp,
                action=PaperAction.OPEN_LONG.value,
                symbol=execution.symbol.value,
                market_price_usdt=execution.market_price_usdt,
                execution_price_usdt=execution.execution_price_usdt,
                rub_per_usdt=execution.rub_per_usdt,
                requested_notional_rub=execution.notional_rub,
                requested_fraction=None,
                spread_cost_rub=execution.spread_cost_rub,
                slippage_cost_rub=execution.slippage_cost_rub,
                fee_rub=execution.fee_rub,
                quantity=execution_quantity,
                balance_before=balance_before,
                balance_after=account.cash_balance,
                realized_pnl_rub=ZERO,
                **_execution_audit(execution),
            )
            session.add(transaction)
            await session.flush()
            await session.refresh(transaction)
            return _fill(transaction)

    async def execute_close(self, execution: CloseExecution) -> PaperFill:
        async with self._sessions() as session, session.begin():
            try:
                execution_quantity = require_accounting_quantity(execution.quantity)
                filled_quantity = require_accounting_quantity(execution.filled_quantity)
            except ValueError as exc:
                raise PaperValidationError(str(exc)) from exc
            if not execution.fill_status == FillStatus.REJECTED.value and execution_quantity != filled_quantity:
                raise PaperValidationError("execution quantity must equal filled quantity")
            account = await self._locked_account(session)
            existing = await self._existing_fill(session, execution.command_id)
            if existing is not None:
                return _fill(existing)
            position = await session.scalar(
                select(PaperPositionRow)
                .where(
                    PaperPositionRow.position_id == execution.position_id,
                    PaperPositionRow.account_id == self._account_id,
                )
                .with_for_update()
            )
            if position is None or position.status != PositionStatus.OPEN.value:
                raise PositionNotFoundError("open paper position not found")
            rejected = execution.fill_status == FillStatus.REJECTED.value
            if not rejected and (
                execution_quantity <= ZERO or execution_quantity > position.quantity
            ):
                raise PaperValidationError("close quantity exceeds open quantity")
            balance_before = account.cash_balance
            realized = ZERO
            is_closed = False
            if not rejected:
                gross = execution.execution_price_usdt * execution_quantity * execution.rub_per_usdt
                cost_basis = position.average_entry_price * execution_quantity * execution.rub_per_usdt
                realized = gross - cost_basis
                account.cash_balance += gross - execution.fee_rub
                account.realized_pnl += realized
                account.total_fees += execution.fee_rub
                position.quantity = canonical_zero(position.quantity - execution_quantity)
                position.current_notional = (
                    position.average_entry_price * position.quantity * execution.rub_per_usdt
                )
                position.realized_pnl += realized
                position.fees_paid += execution.fee_rub
                is_closed = position.quantity == ZERO
                if is_closed:
                    position.status = PositionStatus.CLOSED.value
                    position.closed_at = execution.timestamp
            action = (
                PaperAction.CLOSE
                if is_closed or (rejected and execution.fraction == Decimal("1"))
                else PaperAction.PARTIAL_CLOSE
            )
            transaction = PaperTransactionRow(
                transaction_id=str(uuid4()),
                command_id=execution.command_id,
                account_id=account.account_id,
                position_id=position.position_id,
                timestamp=execution.timestamp,
                action=action.value,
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
                balance_before=balance_before,
                balance_after=account.cash_balance,
                realized_pnl_rub=realized,
                **_execution_audit(execution),
            )
            session.add(transaction)
            await session.flush()
            await session.refresh(transaction)
            return _fill(transaction)

    async def _locked_account(self, session: AsyncSession) -> PaperAccountRow:
        row = await session.scalar(
            select(PaperAccountRow)
            .where(PaperAccountRow.account_id == self._account_id)
            .with_for_update()
        )
        if row is None:
            raise PaperValidationError("paper account is not initialized")
        return row

    @staticmethod
    async def _existing_fill(
        session: AsyncSession, command_id: str
    ) -> PaperTransactionRow | None:
        return await session.scalar(
            select(PaperTransactionRow).where(PaperTransactionRow.command_id == command_id)
        )
