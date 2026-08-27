from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
from sqlalchemy.ext.asyncio import create_async_engine

from monster.api.app import create_app
from monster.common.config import Settings
from monster.market.models import Candle, Symbol, Timeframe
from monster.market.repository import InMemoryCandleRepository
from monster.pump.detector import PumpDetector
from monster.pump.models import PumpState
from monster.pump.service import load_current_pump_histories
from monster.storage.candles import SQLAlchemyCandleRepository
from monster.storage.database import Base, create_session_factory
from tests.helpers import FakeProvider


def series(symbol: Symbol, *, end: datetime, count: int = 61) -> list[Candle]:
    price = Decimal("100")
    values = []
    for index in range(count):
        open_time = end - timedelta(minutes=count - index)
        close_time = open_time + timedelta(minutes=1)
        opened = price
        price *= Decimal("1.0001")
        values.append(Candle(
            symbol=symbol,
            timeframe=Timeframe.ONE_MINUTE,
            open_time=open_time,
            close_time=close_time,
            open=opened,
            high=max(opened, price),
            low=min(opened, price),
            close=price,
            volume=Decimal("100"),
            quote_volume=None,
            number_of_trades=10,
            is_closed=True,
            source="binance",
            event_time=close_time,
            received_at=close_time,
        ))
    return values


def open_candle(symbol: Symbol, *, at: datetime) -> Candle:
    return Candle(
        symbol=symbol,
        timeframe=Timeframe.ONE_MINUTE,
        open_time=at,
        close_time=at + timedelta(minutes=1),
        open=Decimal("100"),
        high=Decimal("101"),
        low=Decimal("99"),
        close=Decimal("100"),
        volume=Decimal("1"),
        quote_volume=None,
        number_of_trades=1,
        is_closed=False,
        source="binance",
        event_time=at,
        received_at=at,
    )


async def test_cold_restart_uses_61_durable_closed_candles_not_open_live_slot():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = create_session_factory(engine)
    writer = SQLAlchemyCandleRepository(sessions)
    end = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=1)
    try:
        await writer.upsert_many([
            candle
            for symbol in tuple(Symbol)
            for candle in (*series(symbol, end=end), open_candle(symbol, at=end))
        ])
        # New repository object models a process restart with no warmed RAM state.
        restarted = SQLAlchemyCandleRepository(sessions)
        as_of = datetime.now(UTC)
        histories = await load_current_pump_histories(
            restarted, tuple(Symbol), as_of=as_of
        )
        value = PumpDetector(tuple(Symbol)).detect_historical(histories, as_of=as_of)

        assert {len(rows) for rows in histories.values()} == {61}
        assert all(all(item.is_closed for item in rows) for rows in histories.values())
        assert value.eligible_symbols == len(tuple(Symbol))
        assert value.state is not PumpState.UNKNOWN_DATA
    finally:
        await engine.dispose()


async def test_insufficient_durable_history_remains_unknown_data():
    repository = InMemoryCandleRepository()
    as_of = datetime(2026, 8, 21, 10, tzinfo=UTC)
    await repository.upsert_many([
        candle for symbol in tuple(Symbol) for candle in series(symbol, end=as_of, count=60)
    ])
    histories = await load_current_pump_histories(repository, tuple(Symbol), as_of=as_of)
    value = PumpDetector(tuple(Symbol)).detect_historical(histories, as_of=as_of)
    assert value.eligible_symbols == 0
    assert value.state is PumpState.UNKNOWN_DATA


async def test_current_loader_never_uses_future_closed_or_open_candles():
    repository = InMemoryCandleRepository()
    as_of = datetime(2026, 8, 21, 10, tzinfo=UTC)
    baseline = series(Symbol.BTC_USDT, end=as_of)
    future = baseline[-1].model_copy(update={
        "open_time": as_of,
        "close_time": as_of + timedelta(minutes=1),
        "close": Decimal("999999"),
        "event_time": as_of + timedelta(minutes=1),
        "received_at": as_of + timedelta(minutes=1),
    })
    await repository.upsert_many((*baseline, future, open_candle(Symbol.BTC_USDT, at=as_of)))
    histories = await load_current_pump_histories(
        repository, (Symbol.BTC_USDT,), as_of=as_of
    )
    assert [item.open_time for item in histories[Symbol.BTC_USDT]] == [
        item.open_time for item in baseline
    ]
    assert [item.close for item in histories[Symbol.BTC_USDT]] == [
        item.close for item in baseline
    ]


async def test_current_and_history_match_for_identical_as_of_and_source():
    repository = InMemoryCandleRepository()
    as_of = datetime(2026, 8, 21, 10, tzinfo=UTC)
    values = [
        candle for symbol in tuple(Symbol) for candle in series(symbol, end=as_of)
    ]
    await repository.upsert_many(values)
    current_histories = await load_current_pump_histories(
        repository, tuple(Symbol), as_of=as_of
    )
    historical_histories = {
        symbol: tuple(await repository.get_range(
            symbol,
            Timeframe.ONE_MINUTE,
            start_time=as_of - timedelta(minutes=61),
            end_time=as_of + timedelta(minutes=1),
            source="binance",
        ))
        for symbol in tuple(Symbol)
    }
    detector = PumpDetector(tuple(Symbol))
    current = detector.detect_historical(current_histories, as_of=as_of)
    historical = detector.detect_historical(historical_histories, as_of=as_of)
    assert current == historical


async def test_operator_pump_endpoint_warms_from_repository_after_restart():
    repository = InMemoryCandleRepository()
    now = datetime.now(UTC)
    end = now.replace(second=0, microsecond=0) - timedelta(minutes=1)
    await repository.upsert_many([
        candle
        for symbol in tuple(Symbol)
        for candle in (*series(symbol, end=end), open_candle(symbol, at=end))
    ])
    app = create_app(
        Settings(database_required=False, market_data_enabled=False),
        provider=FakeProvider(),
        repository=repository,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/operator/pump")

    assert response.status_code == 200
    payload = response.json()
    assert payload["eligible_symbols"] == len(tuple(Symbol))
    assert payload["state"] != "UNKNOWN_DATA"
    assert payload["mode"] == "RESEARCH_SHADOW_ONLY"
    assert payload["opens_trades"] is False
