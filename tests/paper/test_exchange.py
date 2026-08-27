from decimal import Decimal

import pytest
from pydantic import ValidationError

from monster.market.models import Symbol
from monster.financial.decimal_policy import normalize_accounting_quantity
from monster.paper.errors import (
    AnalyticalPipelineUnavailableError,
    InsufficientBalanceError,
    PositionNotFoundError,
    StaleMarketPriceError,
)
from monster.paper.models import ClosePaperOrder, OpenPaperOrder, PaperAction, PositionStatus
from tests.paper.helpers import FakePaperPriceProvider, make_exchange


async def test_open_position_applies_fee_spread_slippage_and_decimal_precision() -> None:
    exchange, _ = await make_exchange()

    fill = await exchange.open_long(
        OpenPaperOrder(command_id="open-1", symbol=Symbol.SOL_USDT, notional_rub="50")
    )
    account = await exchange.account()
    position = await exchange.position(fill.position_id)

    assert fill.action is PaperAction.OPEN_LONG
    assert fill.execution_price_usdt == Decimal("100.1000")
    assert fill.fee_rub == Decimal("0.05")
    assert fill.spread_cost_rub == fill.slippage_cost_rub
    assert fill.balance_after == Decimal("949.95")
    assert isinstance(fill.quantity, Decimal)
    assert position.quantity == normalize_accounting_quantity(
        Decimal("50") / Decimal("8008")
    )
    assert account.cash_balance == Decimal("949.95")
    assert account.open_positions == 1


async def test_duplicate_command_returns_original_fill_without_duplicate_position() -> None:
    exchange, prices = await make_exchange()
    order = OpenPaperOrder(command_id="same-command", symbol=Symbol.BTC_USDT, notional_rub="50")

    first = await exchange.open_long(order)
    prices.age_seconds = 121
    second = await exchange.open_long(order)
    prices.age_seconds = 0

    assert second == first
    assert len(await exchange.positions()) == 1
    assert (await exchange.account()).cash_balance == Decimal("949.95")


async def test_duplicate_close_returns_original_fill_after_position_is_closed() -> None:
    exchange, _ = await make_exchange()
    opened = await exchange.open_long(
        OpenPaperOrder(command_id="open-once", symbol=Symbol.BTC_USDT, notional_rub="20")
    )
    order = ClosePaperOrder(
        command_id="close-once", position_id=opened.position_id, fraction="1"
    )

    first = await exchange.close(order)
    second = await exchange.close(order)

    assert second == first
    assert (await exchange.account()).closed_trades == 1


async def test_insufficient_balance_rolls_back_account_state() -> None:
    exchange, _ = await make_exchange()
    before = await exchange.account()

    with pytest.raises(InsufficientBalanceError):
        await exchange.open_long(
            OpenPaperOrder(command_id="too-large", symbol=Symbol.ETH_USDT, notional_rub="1000")
        )

    after = await exchange.account()
    assert after == before
    assert await exchange.positions() == []


async def test_partial_then_full_close_calculates_realized_and_unrealized_pnl() -> None:
    exchange, prices = await make_exchange()
    opened = await exchange.open_long(
        OpenPaperOrder(command_id="open", symbol=Symbol.SOL_USDT, notional_rub="50")
    )
    prices.price = Decimal("110")

    partial = await exchange.close(
        ClosePaperOrder(command_id="half", position_id=opened.position_id, fraction="0.5")
    )
    middle = await exchange.position(opened.position_id)
    account_middle = await exchange.account()

    assert partial.action is PaperAction.PARTIAL_CLOSE
    assert middle.status is PositionStatus.OPEN
    assert middle.quantity == opened.quantity - normalize_accounting_quantity(
        opened.quantity / Decimal("2")
    )
    assert middle.unrealized_pnl > 0
    assert account_middle.realized_pnl == partial.realized_pnl_rub
    assert account_middle.unrealized_pnl == middle.unrealized_pnl

    closed = await exchange.close(
        ClosePaperOrder(command_id="rest", position_id=opened.position_id, fraction="1")
    )
    final_position = await exchange.position(opened.position_id)
    final_account = await exchange.account()

    assert closed.action is PaperAction.CLOSE
    assert final_position.status is PositionStatus.CLOSED
    assert final_position.quantity == 0
    assert final_position.unrealized_pnl == 0
    assert final_account.open_positions == 0
    assert final_account.closed_trades == 1
    assert final_account.realized_pnl == partial.realized_pnl_rub + closed.realized_pnl_rub
    assert final_account.total_fees == opened.fee_rub + partial.fee_rub + closed.fee_rub


async def test_mark_to_market_updates_equity_without_persisting_a_trade() -> None:
    exchange, prices = await make_exchange()
    await exchange.open_long(
        OpenPaperOrder(command_id="mark", symbol=Symbol.LINK_USDT, notional_rub="100")
    )
    before = await exchange.account()
    prices.price = Decimal("120")
    after = await exchange.account()

    assert after.cash_balance == before.cash_balance
    assert after.equity > before.equity
    assert after.unrealized_pnl > before.unrealized_pnl


async def test_stale_or_analytically_unavailable_price_is_rejected() -> None:
    stale, _ = await make_exchange(provider=FakePaperPriceProvider(age_seconds=121))
    unavailable, _ = await make_exchange(
        provider=FakePaperPriceProvider(analytical_ready=False)
    )
    order = OpenPaperOrder(command_id="blocked", symbol=Symbol.DOT_USDT, notional_rub="10")

    with pytest.raises(StaleMarketPriceError):
        await stale.open_long(order)
    with pytest.raises(AnalyticalPipelineUnavailableError):
        await unavailable.open_long(order)


async def test_invalid_close_and_missing_position_are_rejected() -> None:
    with pytest.raises(ValidationError):
        ClosePaperOrder(command_id="bad", position_id="id", fraction="0")
    exchange, _ = await make_exchange()
    with pytest.raises(PositionNotFoundError):
        await exchange.close(
            ClosePaperOrder(command_id="missing", position_id="missing", fraction="1")
        )


async def test_multiple_simultaneous_positions_are_independent() -> None:
    exchange, _ = await make_exchange()
    first = await exchange.open_long(
        OpenPaperOrder(command_id="one", symbol=Symbol.BTC_USDT, notional_rub="20")
    )
    second = await exchange.open_long(
        OpenPaperOrder(command_id="two", symbol=Symbol.ETH_USDT, notional_rub="30")
    )

    positions = await exchange.positions()
    assert {item.position_id for item in positions} == {first.position_id, second.position_id}
    assert (await exchange.account()).open_positions == 2
