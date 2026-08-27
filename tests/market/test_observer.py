import asyncio
import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from monster.market.candles import CandleService
from monster.market.models import MarketUpdate, Symbol
from monster.market.observer import MarketObserver
from monster.market.repository import InMemoryCandleRepository
from tests.helpers import FakeProvider, make_candle


def make_update(symbol: Symbol, event_time: datetime) -> MarketUpdate:
    return MarketUpdate(
        provider="test",
        symbol=symbol,
        price=Decimal("1"),
        quantity=Decimal("1"),
        trade_id=1,
        event_time=event_time,
        received_at=datetime.now(UTC),
    )


def make_observer() -> tuple[MarketObserver, FakeProvider]:
    provider = FakeProvider()
    service = CandleService(
        InMemoryCandleRepository(),
        provider,
        max_age_seconds=10,
        future_tolerance_seconds=5,
        backfill_limit=10,
    )
    observer = MarketObserver(
        provider,
        service,
        (Symbol.BTC_USDT, Symbol.ETH_USDT, Symbol.SOL_USDT),
        max_age_seconds=10,
    )
    return observer, provider


def test_readiness_reports_disconnected_missing_and_gap_reasons() -> None:
    observer, _ = make_observer()
    observer.candle_service.unresolved_gaps[Symbol.BTC_USDT] = "missing_1_candles"

    reasons = observer.readiness_reasons(
        database_required=True, database_available=False
    )

    assert "database_unavailable" in reasons
    assert "market_stream_disconnected" in reasons
    assert "unresolved_gaps:BTC/USDT" in reasons
    assert any(
        warning.startswith("missing_trade_data:")
        for warning in observer.trade_freshness_warnings()
    )


def test_readiness_reports_stale_data() -> None:
    observer, provider = make_observer()
    provider.connected = True
    now = datetime.now(UTC)
    for symbol in Symbol:
        observer._latest[symbol] = make_update(symbol, now)
    observer._latest[Symbol.SOL_USDT] = make_update(
        Symbol.SOL_USDT, now - timedelta(seconds=11)
    )

    reasons = observer.readiness_reasons(database_required=False, database_available=False)
    warnings = observer.trade_freshness_warnings()

    assert reasons == []
    assert "stale_trade_data:SOL/USDT" in warnings


async def test_duplicate_trade_ids_are_counted_but_not_filtered(caplog) -> None:
    caplog.set_level(logging.INFO)
    now = datetime.now(UTC)
    first = make_update(Symbol.BTC_USDT, now)
    duplicate = first.model_copy(update={"price": Decimal("2")})
    provider = FakeProvider(events=[first, duplicate])
    service = CandleService(
        InMemoryCandleRepository(),
        provider,
        max_age_seconds=10,
        future_tolerance_seconds=5,
        backfill_limit=10,
    )
    observer = MarketObserver(
        provider,
        service,
        (Symbol.BTC_USDT,),
        max_age_seconds=10,
    )

    await observer.run()

    assert observer.trade_diagnostics.snapshot() == {
        "total_trade_events": 2,
        "unique_trade_ids": 1,
        "duplicate_trade_ids": 1,
    }
    assert observer.latest[Symbol.BTC_USDT].price == Decimal("2")
    market_records = [
        record for record in caplog.records if record.getMessage() == "Market update"
    ]
    assert [record.trade_id for record in market_records] == [1, 1]


async def test_only_accepted_live_closed_candle_enters_decision_channel() -> None:
    candle = make_candle(event_time=datetime.now(UTC))
    provider = FakeProvider(events=[candle])
    service = CandleService(
        InMemoryCandleRepository(), provider, max_age_seconds=10,
        future_tolerance_seconds=5, backfill_limit=10,
    )
    observer = MarketObserver(provider, service, (candle.symbol,), max_age_seconds=10)
    received = asyncio.create_task(anext(observer.subscribe_closed_candles()))
    await asyncio.sleep(0)

    await observer.run(recover_startup=False)

    assert await asyncio.wait_for(received, timeout=1) == candle.model_copy(
        update={"created_at": candle.received_at, "updated_at": candle.received_at}
    )


async def test_forming_and_rest_backfill_candles_never_enter_decision_channel() -> None:
    closed = make_candle(event_time=datetime.now(UTC))
    forming = closed.model_copy(update={"is_closed": False})
    provider = FakeProvider(events=[forming], backfill={closed.symbol: [closed]})
    service = CandleService(
        InMemoryCandleRepository(), provider, max_age_seconds=10,
        future_tolerance_seconds=5, backfill_limit=10,
    )
    observer = MarketObserver(provider, service, (closed.symbol,), max_age_seconds=10)
    received = asyncio.create_task(anext(observer.subscribe_closed_candles()))
    await asyncio.sleep(0)

    await observer.run(recover_startup=True)
    await asyncio.sleep(0)

    assert received.done() is False
    received.cancel()
    try:
        await received
    except asyncio.CancelledError:
        pass
