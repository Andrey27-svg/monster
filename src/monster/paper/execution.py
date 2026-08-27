from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from monster.financial.decimal_policy import (
    canonical_zero,
    normalize_accounting_quantity,
)
from monster.paper.models import ZERO, CloseExecution, OpenExecution, PositionState, PriceQuote
from monster.paper.orderbook import (
    FillStatus,
    OrderBookSnapshot,
    walk_buy_notional,
    walk_sell_quantity,
)


BPS = Decimal("10000")


@dataclass(frozen=True)
class FixedRubUsdtConverter:
    rub_per_usdt: Decimal

    def to_rub(self, amount_usdt: Decimal) -> Decimal:
        return amount_usdt * self.rub_per_usdt


@dataclass(frozen=True)
class ExecutionCostModel:
    fee_bps: Decimal
    spread_bps: Decimal
    slippage_bps: Decimal
    adverse_buffer_bps: Decimal = Decimal("0")

    def open_execution(
        self,
        *,
        command_id: str,
        quote: PriceQuote,
        notional_rub: Decimal,
        converter: FixedRubUsdtConverter,
        thesis_id: str | None,
    ) -> OpenExecution:
        spread_rate = self.spread_bps / BPS
        slippage_rate = self.slippage_bps / BPS
        execution_price = quote.price_usdt * (Decimal("1") + spread_rate + slippage_rate)
        execution_price_rub = converter.to_rub(execution_price)
        quantity = normalize_accounting_quantity(notional_rub / execution_price_rub)
        # The legacy Paper contract treats requested RUB notional as fully
        # filled. Quantity canonicalization must not alter its cash/fee model.
        filled_notional = notional_rub
        fee = notional_rub * self.fee_bps / BPS
        market_notional = converter.to_rub(quote.price_usdt * quantity)
        return OpenExecution(
            command_id=command_id,
            symbol=quote.symbol,
            thesis_id=thesis_id,
            timestamp=quote.as_of,
            market_price_usdt=quote.price_usdt,
            execution_price_usdt=execution_price,
            rub_per_usdt=converter.rub_per_usdt,
            notional_rub=notional_rub,
            quantity=quantity,
            spread_cost_rub=market_notional * spread_rate,
            slippage_cost_rub=market_notional * slippage_rate,
            fee_rub=fee,
            filled_notional_rub=filled_notional,
            maximum_cash_required=notional_rub + fee,
            execution_data_source="legacy_candle_model",
            execution_snapshot_timestamp=quote.as_of,
            best_bid=None,
            best_ask=None,
            spread=None,
            requested_quantity=quantity,
            filled_quantity=quantity,
            vwap=execution_price,
            worst_price=execution_price,
            consumed_levels=0,
            bid_ask_spread_cost_rub=market_notional * spread_rate,
            depth_slippage_cost_rub=market_notional * slippage_rate,
            adverse_buffer_cost_rub=ZERO,
            fill_status=FillStatus.FILLED.value,
            unfilled_quantity=ZERO,
            fallback_used=True,
        )

    def close_execution(
        self,
        *,
        command_id: str,
        quote: PriceQuote,
        position: PositionState,
        fraction: Decimal,
        converter: FixedRubUsdtConverter,
    ) -> CloseExecution:
        spread_rate = self.spread_bps / BPS
        slippage_rate = self.slippage_bps / BPS
        execution_price = quote.price_usdt * (Decimal("1") - spread_rate - slippage_rate)
        quantity = (
            canonical_zero(position.quantity)
            if fraction == Decimal("1")
            else normalize_accounting_quantity(position.quantity * fraction)
        )
        market_notional = converter.to_rub(quote.price_usdt * quantity)
        execution_notional = converter.to_rub(execution_price * quantity)
        return CloseExecution(
            command_id=command_id,
            position_id=position.position_id,
            timestamp=quote.as_of,
            fraction=fraction,
            market_price_usdt=quote.price_usdt,
            execution_price_usdt=execution_price,
            rub_per_usdt=converter.rub_per_usdt,
            quantity=quantity,
            spread_cost_rub=market_notional * spread_rate,
            slippage_cost_rub=market_notional * slippage_rate,
            fee_rub=execution_notional * self.fee_bps / BPS,
            execution_data_source="legacy_candle_model",
            execution_snapshot_timestamp=quote.as_of,
            best_bid=None,
            best_ask=None,
            spread=None,
            requested_quantity=quantity,
            filled_quantity=quantity,
            vwap=execution_price,
            worst_price=execution_price,
            consumed_levels=0,
            bid_ask_spread_cost_rub=market_notional * spread_rate,
            depth_slippage_cost_rub=market_notional * slippage_rate,
            adverse_buffer_cost_rub=ZERO,
            fill_status=FillStatus.FILLED.value,
            unfilled_quantity=ZERO,
            fallback_used=True,
        )

    def realistic_open_execution(
        self,
        *,
        command_id: str,
        snapshot: OrderBookSnapshot,
        reference_quote: PriceQuote,
        notional_rub: Decimal,
        converter: FixedRubUsdtConverter,
        thesis_id: str | None,
    ) -> OpenExecution:
        depth = walk_buy_notional(snapshot, notional_rub / converter.rub_per_usdt)
        buffer_rate = self.adverse_buffer_bps / BPS
        vwap = depth.vwap
        execution_price = (
            vwap * (Decimal("1") + buffer_rate)
            if vwap is not None
            else reference_quote.price_usdt
        )
        filled_quantity = normalize_accounting_quantity(depth.filled_quantity)
        requested_quantity = normalize_accounting_quantity(depth.requested_quantity)
        unfilled_quantity = canonical_zero(requested_quantity - filled_quantity)
        filled_notional_rub = converter.to_rub(execution_price * filled_quantity)
        fee = filled_notional_rub * self.fee_bps / BPS
        spread_cost = ZERO
        if snapshot.best_bid is not None and snapshot.best_ask is not None:
            midpoint = (snapshot.best_bid + snapshot.best_ask) / Decimal("2")
            spread_cost = converter.to_rub(
                (snapshot.best_ask - midpoint) * filled_quantity
            )
        depth_cost = converter.to_rub(depth.depth_slippage_usdt)
        adverse_cost = converter.to_rub(
            (execution_price - vwap) * filled_quantity
        ) if vwap is not None else ZERO
        maximum_fee = notional_rub * self.fee_bps / BPS
        return OpenExecution(
            command_id=command_id,
            symbol=snapshot.symbol,
            thesis_id=thesis_id,
            timestamp=snapshot.timestamp,
            market_price_usdt=reference_quote.price_usdt,
            execution_price_usdt=execution_price,
            rub_per_usdt=converter.rub_per_usdt,
            notional_rub=notional_rub,
            quantity=filled_quantity,
            spread_cost_rub=spread_cost,
            slippage_cost_rub=depth_cost + adverse_cost,
            fee_rub=fee,
            filled_notional_rub=filled_notional_rub,
            maximum_cash_required=notional_rub + maximum_fee,
            execution_data_source=snapshot.source,
            execution_snapshot_timestamp=snapshot.timestamp,
            best_bid=snapshot.best_bid,
            best_ask=snapshot.best_ask,
            spread=snapshot.spread,
            requested_quantity=requested_quantity,
            filled_quantity=filled_quantity,
            vwap=vwap,
            worst_price=depth.worst_price,
            consumed_levels=depth.consumed_levels,
            bid_ask_spread_cost_rub=spread_cost,
            depth_slippage_cost_rub=depth_cost,
            adverse_buffer_cost_rub=adverse_cost,
            fill_status=depth.status.value,
            unfilled_quantity=unfilled_quantity,
            fallback_used=False,
        )

    def realistic_close_execution(
        self,
        *,
        command_id: str,
        snapshot: OrderBookSnapshot,
        reference_quote: PriceQuote,
        position: PositionState,
        fraction: Decimal,
        converter: FixedRubUsdtConverter,
    ) -> CloseExecution:
        requested_quantity = (
            canonical_zero(position.quantity)
            if fraction == Decimal("1")
            else normalize_accounting_quantity(position.quantity * fraction)
        )
        depth = walk_sell_quantity(snapshot, requested_quantity)
        filled_quantity = normalize_accounting_quantity(depth.filled_quantity)
        unfilled_quantity = canonical_zero(requested_quantity - filled_quantity)
        buffer_rate = self.adverse_buffer_bps / BPS
        vwap = depth.vwap
        execution_price = (
            vwap * (Decimal("1") - buffer_rate)
            if vwap is not None
            else reference_quote.price_usdt
        )
        execution_notional = converter.to_rub(execution_price * filled_quantity)
        spread_cost = ZERO
        if snapshot.best_bid is not None and snapshot.best_ask is not None:
            midpoint = (snapshot.best_bid + snapshot.best_ask) / Decimal("2")
            spread_cost = converter.to_rub(
                (midpoint - snapshot.best_bid) * filled_quantity
            )
        depth_cost = converter.to_rub(depth.depth_slippage_usdt)
        adverse_cost = converter.to_rub(
            (vwap - execution_price) * filled_quantity
        ) if vwap is not None else ZERO
        return CloseExecution(
            command_id=command_id,
            position_id=position.position_id,
            timestamp=snapshot.timestamp,
            fraction=fraction,
            market_price_usdt=reference_quote.price_usdt,
            execution_price_usdt=execution_price,
            rub_per_usdt=converter.rub_per_usdt,
            quantity=filled_quantity,
            spread_cost_rub=spread_cost,
            slippage_cost_rub=depth_cost + adverse_cost,
            fee_rub=execution_notional * self.fee_bps / BPS,
            execution_data_source=snapshot.source,
            execution_snapshot_timestamp=snapshot.timestamp,
            best_bid=snapshot.best_bid,
            best_ask=snapshot.best_ask,
            spread=snapshot.spread,
            requested_quantity=requested_quantity,
            filled_quantity=filled_quantity,
            vwap=vwap,
            worst_price=depth.worst_price,
            consumed_levels=depth.consumed_levels,
            bid_ask_spread_cost_rub=spread_cost,
            depth_slippage_cost_rub=depth_cost,
            adverse_buffer_cost_rub=adverse_cost,
            fill_status=depth.status.value,
            unfilled_quantity=unfilled_quantity,
            fallback_used=False,
        )
