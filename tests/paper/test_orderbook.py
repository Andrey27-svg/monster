from decimal import Decimal

import pytest

from monster.market.models import Symbol
from monster.paper.errors import StaleOrderBookError
from monster.paper.models import ClosePaperOrder, OpenPaperOrder
from monster.paper.orderbook import FillStatus, walk_buy_notional, walk_sell_quantity
from tests.paper.helpers import (
    FakeExecutionDataProvider,
    make_exchange,
    make_order_book,
)


def test_open_walks_asks_for_one_level_full_fill() -> None:
    result = walk_buy_notional(make_order_book(), Decimal("101"))

    assert result.status is FillStatus.FILLED
    assert result.filled_quantity == Decimal("1")
    assert result.vwap == Decimal("101")
    assert result.best_price == Decimal("101")
    assert result.worst_price == Decimal("101")
    assert result.consumed_levels == 1
    assert result.depth_slippage_usdt == 0


def test_multi_level_ask_walk_calculates_exact_vwap_and_depth_slippage() -> None:
    result = walk_buy_notional(make_order_book(), Decimal("305"))

    assert result.status is FillStatus.FILLED
    assert result.filled_quantity == Decimal("3")
    assert result.vwap == Decimal("305") / Decimal("3")
    assert result.worst_price == Decimal("102")
    assert result.consumed_levels == 2
    assert result.depth_slippage_usdt == Decimal("2")


def test_close_walks_bids_and_partial_fill_reports_unfilled_quantity() -> None:
    full = walk_sell_quantity(make_order_book(), Decimal("3"))
    partial = walk_sell_quantity(make_order_book(bids=(("99", "1"),)), Decimal("2"))

    assert full.vwap == Decimal("295") / Decimal("3")
    assert full.depth_slippage_usdt == Decimal("2")
    assert full.consumed_levels == 2
    assert partial.status is FillStatus.PARTIALLY_FILLED
    assert partial.filled_quantity == Decimal("1")
    assert partial.unfilled_quantity == Decimal("1")


async def test_realistic_open_uses_ask_and_close_uses_bid_with_separate_costs() -> None:
    execution_provider = FakeExecutionDataProvider(
        make_order_book(bids=(("99", "10"),), asks=(("101", "10"),))
    )
    exchange, _ = await make_exchange(
        execution_provider=execution_provider,
        rub_per_usdt=Decimal("1"),
    )

    opened = await exchange.open_long(
        OpenPaperOrder(command_id="depth-open", symbol=Symbol.SOL_USDT, notional_rub="101")
    )
    closed = await exchange.close(
        ClosePaperOrder(command_id="depth-close", position_id=opened.position_id, fraction="1")
    )

    assert opened.execution_price_usdt == Decimal("101")
    assert opened.vwap == Decimal("101")
    assert opened.best_ask == Decimal("101")
    assert opened.fill_status == "FILLED"
    assert opened.bid_ask_spread_cost_rub == Decimal("1")
    assert opened.depth_slippage_cost_rub == 0
    assert opened.adverse_buffer_cost_rub == 0
    assert opened.fee_rub == Decimal("0.101")
    assert opened.fallback_used is False
    assert closed.execution_price_usdt == Decimal("99")
    assert closed.best_bid == Decimal("99")


async def test_partial_open_uses_only_available_depth_and_rejected_open_changes_no_cash() -> None:
    partial_provider = FakeExecutionDataProvider(
        make_order_book(asks=(("101", "1"),), bids=(("99", "1"),))
    )
    partial_exchange, _ = await make_exchange(
        execution_provider=partial_provider,
        rub_per_usdt=Decimal("1"),
    )
    partial = await partial_exchange.open_long(
        OpenPaperOrder(command_id="partial", symbol=Symbol.SOL_USDT, notional_rub="202")
    )
    position = await partial_exchange.position(partial.position_id)

    assert partial.fill_status == "PARTIALLY_FILLED"
    assert partial.filled_quantity == Decimal("1")
    assert partial.unfilled_quantity == Decimal("1")
    assert position.quantity == Decimal("1")
    assert position.initial_notional == Decimal("101")

    rejected_provider = FakeExecutionDataProvider(
        make_order_book(asks=(), bids=(("99", "1"),))
    )
    rejected_exchange, _ = await make_exchange(
        execution_provider=rejected_provider,
        rub_per_usdt=Decimal("1"),
    )
    before = await rejected_exchange.account()
    rejected = await rejected_exchange.open_long(
        OpenPaperOrder(command_id="rejected", symbol=Symbol.SOL_USDT, notional_rub="50")
    )
    after = await rejected_exchange.account()

    assert rejected.fill_status == "REJECTED"
    assert rejected.position_id is None
    assert rejected.filled_quantity == 0
    assert after.cash_balance == before.cash_balance
    assert await rejected_exchange.positions() == []


async def test_insufficient_bid_depth_partially_closes_only_filled_quantity() -> None:
    provider = FakeExecutionDataProvider(
        make_order_book(bids=(("99", "10"),), asks=(("101", "10"),))
    )
    exchange, _ = await make_exchange(
        execution_provider=provider,
        rub_per_usdt=Decimal("1"),
    )
    opened = await exchange.open_long(
        OpenPaperOrder(command_id="open-for-partial-close", symbol=Symbol.SOL_USDT, notional_rub="101")
    )
    provider.snapshot = make_order_book(bids=(("99", "0.4"),), asks=(("101", "10"),))

    fill = await exchange.close(
        ClosePaperOrder(command_id="partial-close-depth", position_id=opened.position_id, fraction="1")
    )
    position = await exchange.position(opened.position_id)

    assert fill.fill_status == "PARTIALLY_FILLED"
    assert fill.filled_quantity == Decimal("0.4")
    assert fill.unfilled_quantity == Decimal("0.6")
    assert position.quantity == Decimal("0.6")


async def test_stale_order_book_is_rejected_without_silent_fallback() -> None:
    exchange, _ = await make_exchange(
        execution_provider=FakeExecutionDataProvider(make_order_book(age_seconds=3)),
        rub_per_usdt=Decimal("1"),
    )

    with pytest.raises(StaleOrderBookError):
        await exchange.open_long(
            OpenPaperOrder(command_id="stale-book", symbol=Symbol.SOL_USDT, notional_rub="50")
        )


async def test_explicit_fallback_uses_legacy_model_and_marks_audit() -> None:
    exchange, _ = await make_exchange(
        execution_provider=FakeExecutionDataProvider(make_order_book(age_seconds=3)),
        rub_per_usdt=Decimal("1"),
        fallback_enabled=True,
    )

    fill = await exchange.open_long(
        OpenPaperOrder(command_id="explicit-fallback", symbol=Symbol.SOL_USDT, notional_rub="50")
    )

    assert fill.execution_data_source == "legacy_candle_model"
    assert fill.fallback_used is True
    assert fill.fill_status == "FILLED"


async def test_comparison_reports_old_and_realistic_models_without_account_mutation() -> None:
    exchange, _ = await make_exchange(
        execution_provider=FakeExecutionDataProvider(make_order_book()),
        rub_per_usdt=Decimal("1"),
    )
    before = await exchange.account()

    comparison = await exchange.compare_open(Symbol.SOL_USDT, Decimal("50"))

    assert comparison.old_model.model == "old"
    assert comparison.old_model.fallback_used is True
    assert comparison.realistic_model.model == "realistic"
    assert comparison.realistic_model.execution_price_usdt == Decimal("101")
    assert comparison.realistic_model.fallback_used is False
    assert await exchange.account() == before


async def test_realistic_duplicate_command_returns_original_depth_audit() -> None:
    provider = FakeExecutionDataProvider(make_order_book())
    exchange, _ = await make_exchange(
        execution_provider=provider,
        rub_per_usdt=Decimal("1"),
    )
    order = OpenPaperOrder(command_id="realistic-retry", symbol=Symbol.SOL_USDT, notional_rub="50")
    first = await exchange.open_long(order)
    provider.snapshot = make_order_book(asks=(("120", "10"),), bids=(("119", "10"),))

    second = await exchange.open_long(order)

    assert second == first
    assert second.best_ask == Decimal("101")
