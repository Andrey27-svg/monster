from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from monster.market.models import Symbol
from monster.paper.errors import (
    AnalyticalPipelineUnavailableError,
    PaperExchangeError,
    PaperValidationError,
    PositionNotFoundError,
    StaleMarketPriceError,
    StaleOrderBookError,
)
from monster.paper.execution import ExecutionCostModel, FixedRubUsdtConverter
from monster.paper.models import (
    ZERO,
    AccountSnapshot,
    ClosePaperOrder,
    ExecutionComparison,
    ExecutionModelReport,
    OpenPaperOrder,
    PaperFill,
    PositionSnapshot,
    PositionState,
    PositionStatus,
    PriceQuote,
)
from monster.paper.provider import PaperMarketPriceProvider
from monster.paper.provider import MarketExecutionDataProvider
from monster.paper.repository import PaperRepository


class PaperExchange:
    """Paper-only exchange. It has no real execution or Scanner dependency."""

    def __init__(
        self,
        repository: PaperRepository,
        price_provider: PaperMarketPriceProvider,
        cost_model: ExecutionCostModel,
        converter: FixedRubUsdtConverter,
        *,
        starting_balance: Decimal,
        max_price_age_seconds: Decimal,
        execution_data_provider: MarketExecutionDataProvider | None = None,
        max_order_book_age_seconds: Decimal = Decimal("2"),
        fallback_enabled: bool = False,
    ) -> None:
        self._repository = repository
        self._prices = price_provider
        self._costs = cost_model
        self._converter = converter
        self._starting_balance = starting_balance
        self._max_price_age_seconds = max_price_age_seconds
        self._execution_data = execution_data_provider
        self._max_order_book_age_seconds = max_order_book_age_seconds
        self._fallback_enabled = fallback_enabled

    async def initialize(self) -> None:
        await self._repository.ensure_account(self._starting_balance)

    async def open_long(self, order: OpenPaperOrder) -> PaperFill:
        existing = await self._repository.get_fill(order.command_id)
        if existing is not None:
            return existing
        quote = await self._validated_quote(order.symbol)
        execution = await self._open_execution(order, quote)
        return await self._repository.execute_open(execution)

    async def close(self, order: ClosePaperOrder) -> PaperFill:
        existing = await self._repository.get_fill(order.command_id)
        if existing is not None:
            return existing
        position = await self._repository.get_position(order.position_id)
        if position is None or position.status is not PositionStatus.OPEN:
            raise PositionNotFoundError("open paper position not found")
        if order.fraction <= ZERO or order.fraction > Decimal("1"):
            raise PaperValidationError("fraction must be in (0, 1]")
        quote = await self._validated_quote(position.symbol)
        execution = await self._close_execution(order, position, quote)
        return await self._repository.execute_close(execution)

    async def compare_open(
        self, symbol: Symbol, notional_rub: Decimal
    ) -> ExecutionComparison:
        quote = await self._validated_quote(symbol)
        old = self._costs.open_execution(
            command_id="comparison-old",
            quote=quote,
            notional_rub=notional_rub,
            converter=self._converter,
            thesis_id=None,
        )
        if self._execution_data is None:
            raise PaperValidationError("realistic execution provider unavailable")
        snapshot = await self._execution_data.get_order_book(symbol)
        self._validate_order_book(snapshot, symbol)
        realistic = self._costs.realistic_open_execution(
            command_id="comparison-realistic",
            snapshot=snapshot,
            reference_quote=quote,
            notional_rub=notional_rub,
            converter=self._converter,
            thesis_id=None,
        )
        old_cost = old.bid_ask_spread_cost_rub + old.depth_slippage_cost_rub + old.fee_rub
        realistic_cost = (
            realistic.bid_ask_spread_cost_rub
            + realistic.depth_slippage_cost_rub
            + realistic.adverse_buffer_cost_rub
            + realistic.fee_rub
        )
        return ExecutionComparison(
            symbol=symbol,
            notional_rub=notional_rub,
            old_model=self._report("old", old),
            realistic_model=self._report("realistic", realistic),
            execution_price_difference_usdt=(
                realistic.execution_price_usdt - old.execution_price_usdt
            ),
            total_cost_difference_rub=realistic_cost - old_cost,
        )

    async def account(self) -> AccountSnapshot:
        account = await self._repository.get_account()
        positions = await self._repository.list_positions()
        open_positions = [item for item in positions if item.status is PositionStatus.OPEN]
        snapshots = [await self._mark_position(item) for item in open_positions]
        current_value = sum((item.current_notional for item in snapshots), ZERO)
        unrealized = sum((item.unrealized_pnl for item in snapshots), ZERO)
        return AccountSnapshot(
            account_id=account.account_id,
            currency=account.currency,
            starting_balance=account.starting_balance,
            cash_balance=account.cash_balance,
            reserved_balance=account.reserved_balance,
            equity=account.cash_balance + account.reserved_balance + current_value,
            realized_pnl=account.realized_pnl,
            unrealized_pnl=unrealized,
            total_fees=account.total_fees,
            open_positions=len(open_positions),
            closed_trades=await self._repository.count_closed_positions(),
        )

    async def positions(self) -> list[PositionSnapshot]:
        return [await self._mark_position(item) for item in await self._repository.list_positions()]

    async def position(self, position_id: str) -> PositionSnapshot:
        position = await self._repository.get_position(position_id)
        if position is None:
            raise PositionNotFoundError("paper position not found")
        return await self._mark_position(position)

    async def _validated_quote(self, symbol: Symbol) -> PriceQuote:
        quote = await self._prices.get_quote(symbol)
        if not quote.analytical_ready:
            raise AnalyticalPipelineUnavailableError("analytical pipeline is not ready")
        if quote.is_stale(max_age_seconds=self._max_price_age_seconds):
            raise StaleMarketPriceError("market price is stale")
        return quote

    async def _open_execution(self, order: OpenPaperOrder, quote: PriceQuote):
        if self._execution_data is not None:
            try:
                snapshot = await self._execution_data.get_order_book(order.symbol)
                self._validate_order_book(snapshot, order.symbol)
                return self._costs.realistic_open_execution(
                    command_id=order.command_id,
                    snapshot=snapshot,
                    reference_quote=quote,
                    notional_rub=order.notional_rub,
                    converter=self._converter,
                    thesis_id=order.thesis_id,
                )
            except PaperExchangeError:
                if not self._fallback_enabled:
                    raise
        if self._execution_data is None and not self._fallback_enabled:
            raise PaperValidationError("realistic execution provider unavailable")
        return self._costs.open_execution(
            command_id=order.command_id,
            quote=quote,
            notional_rub=order.notional_rub,
            converter=self._converter,
            thesis_id=order.thesis_id,
        )

    async def _close_execution(
        self, order: ClosePaperOrder, position: PositionState, quote: PriceQuote
    ):
        if self._execution_data is not None:
            try:
                snapshot = await self._execution_data.get_order_book(position.symbol)
                self._validate_order_book(snapshot, position.symbol)
                return self._costs.realistic_close_execution(
                    command_id=order.command_id,
                    snapshot=snapshot,
                    reference_quote=quote,
                    position=position,
                    fraction=order.fraction,
                    converter=self._converter,
                )
            except PaperExchangeError:
                if not self._fallback_enabled:
                    raise
        if self._execution_data is None and not self._fallback_enabled:
            raise PaperValidationError("realistic execution provider unavailable")
        return self._costs.close_execution(
            command_id=order.command_id,
            quote=quote,
            position=position,
            fraction=order.fraction,
            converter=self._converter,
        )

    def _validate_order_book(self, snapshot, expected_symbol: Symbol) -> None:
        if snapshot.symbol is not expected_symbol:
            raise PaperValidationError("order book symbol mismatch")
        if snapshot.is_stale(max_age_seconds=self._max_order_book_age_seconds):
            raise StaleOrderBookError("order book snapshot is stale")

    @staticmethod
    def _report(model: str, execution) -> ExecutionModelReport:
        return ExecutionModelReport(
            model=model,
            execution_data_source=execution.execution_data_source,
            execution_snapshot_timestamp=execution.execution_snapshot_timestamp,
            best_bid=execution.best_bid,
            best_ask=execution.best_ask,
            spread=execution.spread,
            execution_price_usdt=execution.execution_price_usdt,
            requested_quantity=execution.requested_quantity,
            filled_quantity=execution.filled_quantity,
            unfilled_quantity=execution.unfilled_quantity,
            vwap=execution.vwap,
            worst_price=execution.worst_price,
            fill_status=execution.fill_status,
            consumed_levels=execution.consumed_levels,
            bid_ask_spread_cost_rub=execution.bid_ask_spread_cost_rub,
            depth_slippage_cost_rub=execution.depth_slippage_cost_rub,
            adverse_buffer_cost_rub=execution.adverse_buffer_cost_rub,
            fee_rub=execution.fee_rub,
            fallback_used=execution.fallback_used,
        )

    async def _mark_position(self, position: PositionState) -> PositionSnapshot:
        if position.status is PositionStatus.CLOSED:
            return PositionSnapshot(
                **position.model_dump(exclude={"current_notional"}),
                current_notional=ZERO,
                current_price_usdt=None,
                unrealized_pnl=ZERO,
            )
        quote = await self._validated_quote(position.symbol)
        current_notional = self._converter.to_rub(quote.price_usdt * position.quantity)
        remaining_basis = self._converter.to_rub(
            position.average_entry_price * position.quantity
        )
        return PositionSnapshot(
            **position.model_dump(exclude={"current_notional"}),
            current_notional=current_notional,
            current_price_usdt=quote.price_usdt,
            unrealized_pnl=current_notional - remaining_basis,
        )
