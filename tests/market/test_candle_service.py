from datetime import UTC, datetime, timedelta

from monster.market.candles import CandleService
from monster.market.models import Symbol, Timeframe
from monster.market.repository import InMemoryCandleRepository
from tests.helpers import FakeProvider, make_candle


def make_service(
    repository: InMemoryCandleRepository, provider: FakeProvider
) -> CandleService:
    return CandleService(
        repository,
        provider,
        max_age_seconds=10,
        future_tolerance_seconds=5,
        backfill_limit=500,
    )


async def test_forming_candle_transitions_to_closed_without_duplicate() -> None:
    repository = InMemoryCandleRepository()
    service = make_service(repository, FakeProvider())
    opened = datetime(2026, 8, 9, 12, 0, tzinfo=UTC)

    await service.process(make_candle(open_time=opened, close="101", is_closed=False))
    await service.process(make_candle(open_time=opened, close="102", is_closed=True))
    candles = await repository.get_latest(Symbol.BTC_USDT, Timeframe.ONE_MINUTE, limit=10)

    assert len(candles) == 1
    assert candles[0].close == 102
    assert candles[0].is_closed is True


async def test_closed_candle_cannot_regress_to_forming() -> None:
    repository = InMemoryCandleRepository()
    service = make_service(repository, FakeProvider())
    opened = datetime(2026, 8, 9, 12, 0, tzinfo=UTC)

    await service.process(make_candle(open_time=opened, close="102", is_closed=True))
    stored = await service.process(
        make_candle(open_time=opened, close="99", is_closed=False)
    )

    assert stored is not None
    assert stored.close == 102
    assert stored.is_closed is True


async def test_gap_is_detected_and_recovered_through_rest_provider() -> None:
    repository = InMemoryCandleRepository()
    opened = datetime(2026, 8, 9, 12, 0, tzinfo=UTC)
    previous = make_candle(open_time=opened)
    missing = make_candle(open_time=opened + timedelta(minutes=1))
    current = make_candle(open_time=opened + timedelta(minutes=2))
    provider = FakeProvider(backfill={Symbol.BTC_USDT: [missing]})
    service = make_service(repository, provider)
    await repository.upsert(previous)

    await service.process(current)

    candles = await repository.get_range(
        Symbol.BTC_USDT,
        Timeframe.ONE_MINUTE,
        start_time=opened,
        end_time=opened + timedelta(minutes=3),
    )
    assert [candle.open_time for candle in candles] == [
        opened,
        opened + timedelta(minutes=1),
        opened + timedelta(minutes=2),
    ]
    assert service.metrics.detected_gaps == 1
    assert service.metrics.recovered_gaps == 1
    assert not service.unresolved_gaps


async def test_failed_gap_recovery_remains_degraded() -> None:
    repository = InMemoryCandleRepository()
    opened = datetime(2026, 8, 9, 12, 0, tzinfo=UTC)
    provider = FakeProvider()
    service = make_service(repository, provider)
    await repository.upsert(make_candle(open_time=opened))

    await service.process(make_candle(open_time=opened + timedelta(minutes=2)))

    assert service.metrics.detected_gaps == 1
    assert service.metrics.recovered_gaps == 0
    assert service.unresolved_gaps[Symbol.BTC_USDT] == "missing_1_candles"


async def test_startup_backfill_uses_configured_lookback() -> None:
    repository = InMemoryCandleRepository()
    candles = [
        make_candle(
            Symbol.ETH_USDT,
            open_time=datetime(2026, 8, 9, 12, minute, tzinfo=UTC),
        )
        for minute in range(3)
    ]
    provider = FakeProvider(backfill={Symbol.ETH_USDT: candles})
    service = make_service(repository, provider)

    await service.recover_startup((Symbol.ETH_USDT,), Timeframe.ONE_MINUTE)

    assert provider.fetch_calls[0]["limit"] == 500
    stored = await repository.get_latest(
        Symbol.ETH_USDT, Timeframe.ONE_MINUTE, limit=10
    )
    assert len(stored) == 3
    assert Symbol.ETH_USDT not in service.unresolved_gaps


async def test_stale_candle_is_rejected() -> None:
    repository = InMemoryCandleRepository()
    service = make_service(repository, FakeProvider())
    stale = make_candle(event_time=datetime.now(UTC) - timedelta(seconds=11))

    result = await service.process(stale)

    assert result is None
    assert service.metrics.stale_events == 1
    assert await repository.get_latest(
        Symbol.BTC_USDT, Timeframe.ONE_MINUTE, limit=10
    ) == []


async def test_far_future_candle_is_rejected() -> None:
    repository = InMemoryCandleRepository()
    service = make_service(repository, FakeProvider())
    future = datetime.now(UTC) + timedelta(seconds=6)
    candle = make_candle(open_time=future, event_time=future)

    result = await service.process(candle)

    assert result is None
    assert service.metrics.errors == 1
