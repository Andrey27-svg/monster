from decimal import Decimal

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import Session

from monster.market.models import Symbol
from monster.paper.errors import InsufficientBalanceError
from monster.paper.execution import ExecutionCostModel, FixedRubUsdtConverter
from monster.paper.models import OpenPaperOrder
from monster.paper.service import PaperExchange
from monster.storage.database import Base, create_session_factory
from monster.storage.models import PaperTransactionRow
from monster.storage.paper import SQLAlchemyPaperRepository
from tests.paper.helpers import (
    FakeExecutionDataProvider,
    FakePaperPriceProvider,
    make_order_book,
)


async def test_sql_paper_repository_survives_repository_restart_and_is_idempotent() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = create_session_factory(engine)
    first_repository = SQLAlchemyPaperRepository(sessions)
    exchange = PaperExchange(
        first_repository,
        FakePaperPriceProvider(),
        ExecutionCostModel(Decimal("10"), Decimal("5"), Decimal("5")),
        FixedRubUsdtConverter(Decimal("80")),
        starting_balance=Decimal("1000"),
        max_price_age_seconds=Decimal("120"),
        fallback_enabled=True,
    )
    await exchange.initialize()
    order = OpenPaperOrder(command_id="persistent", symbol=Symbol.SOL_USDT, notional_rub="50")
    original = await exchange.open_long(order)

    restarted = PaperExchange(
        SQLAlchemyPaperRepository(sessions),
        FakePaperPriceProvider(),
        ExecutionCostModel(Decimal("10"), Decimal("5"), Decimal("5")),
        FixedRubUsdtConverter(Decimal("80")),
        starting_balance=Decimal("1000"),
        max_price_age_seconds=Decimal("120"),
        fallback_enabled=True,
    )
    await restarted.initialize()
    duplicate = await restarted.open_long(order)

    assert duplicate == original
    assert len(await restarted.positions()) == 1
    assert (await restarted.account()).cash_balance.quantize(Decimal("0.01")) == Decimal(
        "949.95"
    )
    await engine.dispose()


async def test_sql_failed_operation_rolls_back_cash_position_and_audit() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    repository = SQLAlchemyPaperRepository(create_session_factory(engine))
    exchange = PaperExchange(
        repository,
        FakePaperPriceProvider(),
        ExecutionCostModel(Decimal("10"), Decimal("5"), Decimal("5")),
        FixedRubUsdtConverter(Decimal("80")),
        starting_balance=Decimal("1000"),
        max_price_age_seconds=Decimal("120"),
        fallback_enabled=True,
    )
    await exchange.initialize()

    with pytest.raises(InsufficientBalanceError):
        await exchange.open_long(
            OpenPaperOrder(command_id="rollback", symbol=Symbol.BTC_USDT, notional_rub="1000")
        )

    assert (await repository.get_account()).cash_balance == Decimal("1000")
    assert await repository.list_positions() == []
    await engine.dispose()


async def test_sql_flush_failure_atomically_rolls_back_all_paper_mutations() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    repository = SQLAlchemyPaperRepository(create_session_factory(engine))
    exchange = PaperExchange(
        repository,
        FakePaperPriceProvider(),
        ExecutionCostModel(Decimal("10"), Decimal("5"), Decimal("5")),
        FixedRubUsdtConverter(Decimal("80")),
        starting_balance=Decimal("1000"),
        max_price_age_seconds=Decimal("120"),
        fallback_enabled=True,
    )
    await exchange.initialize()

    def fail_audit_flush(session, _flush_context, _instances) -> None:
        if any(
            isinstance(item, PaperTransactionRow) and item.command_id == "forced-failure"
            for item in session.new
        ):
            raise RuntimeError("injected audit failure")

    event.listen(Session, "before_flush", fail_audit_flush)
    try:
        with pytest.raises(RuntimeError, match="injected audit failure"):
            await exchange.open_long(
                OpenPaperOrder(
                    command_id="forced-failure",
                    symbol=Symbol.BTC_USDT,
                    notional_rub="50",
                )
            )
    finally:
        event.remove(Session, "before_flush", fail_audit_flush)

    assert (await repository.get_account()).cash_balance.quantize(Decimal("0.01")) == Decimal(
        "1000.00"
    )
    assert await repository.list_positions() == []
    assert await repository.get_fill("forced-failure") is None
    await engine.dispose()


async def test_realistic_execution_audit_survives_repository_restart() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = create_session_factory(engine)
    repository = SQLAlchemyPaperRepository(sessions)
    exchange = PaperExchange(
        repository,
        FakePaperPriceProvider(),
        ExecutionCostModel(Decimal("10"), Decimal("5"), Decimal("5")),
        FixedRubUsdtConverter(Decimal("1")),
        starting_balance=Decimal("1000"),
        max_price_age_seconds=Decimal("120"),
        execution_data_provider=FakeExecutionDataProvider(make_order_book()),
        max_order_book_age_seconds=Decimal("2"),
    )
    await exchange.initialize()
    fill = await exchange.open_long(
        OpenPaperOrder(command_id="persistent-depth", symbol=Symbol.SOL_USDT, notional_rub="101")
    )

    persisted = await SQLAlchemyPaperRepository(sessions).get_fill("persistent-depth")

    assert persisted is not None
    assert persisted.transaction_id == fill.transaction_id
    assert persisted.execution_data_source == "synthetic_depth"
    assert persisted.best_bid == Decimal("99")
    assert persisted.best_ask == Decimal("101")
    assert persisted.vwap == Decimal("101")
    assert persisted.filled_quantity == Decimal("1")
    assert persisted.fill_status == "FILLED"
    assert persisted.fallback_used is False
    await engine.dispose()
