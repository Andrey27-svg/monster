from datetime import UTC, datetime, timedelta

import pytest

from monster.market.models import Symbol, Timeframe
from monster.market.repository import InMemoryCandleRepository
from monster.runtime.market import (
    BackfillIntegrityError,
    BackfillSource,
    MarketBackfillService,
    StartupPlanner,
)
from monster.runtime.models import MarketGap, CoverageStatus, StartupRecoveryPlan
from monster.runtime.repository import InMemoryRuntimeRepository
from tests.helpers import make_candle


NOW = datetime(2026, 8, 11, 12, 10, tzinfo=UTC)


def candle(minute: int, *, close: str = "101", source: str = "binance"):
    return make_candle(open_time=NOW - timedelta(minutes=minute), close=close).model_copy(
        update={"source": source}
    )


def plan(start: datetime, end: datetime, count: int) -> StartupRecoveryPlan:
    return StartupRecoveryPlan(
        created_at=NOW, financial_reconciliation="CONSISTENT",
        gaps=(MarketGap(
            venue="BINANCE", symbol=Symbol.BTC_USDT.value, timeframe="1m", source="binance",
            start_time=start, end_time=end, missing_candles=count,
            status=CoverageStatus.MISSING, critical=True,
        ),), estimated_requests=1, estimated_storage_bytes=count * 320,
    )


async def test_planner_estimates_long_gaps_without_loading_candles() -> None:
    repository = InMemoryCandleRepository()
    source = BackfillSource(venue="BINANCE", source="binance", fetch=lambda **_: None, critical=True)
    for hours in (1, 8, 24, 24 * 7, 24 * 30):
        latest = candle(hours * 60 + 1)
        repository = InMemoryCandleRepository()
        await repository.upsert(latest)
        result = await StartupPlanner(repository).build(
            sources=[source], symbols=[Symbol.BTC_USDT], timeframe=Timeframe.ONE_MINUTE,
            now=NOW, financial_reconciliation="CONSISTENT", available_disk_bytes=10**12,
        )
        assert result.gaps[0].missing_candles == hours * 60
        assert result.estimated_storage_bytes == hours * 60 * 320


async def test_reversed_duplicate_response_is_normalized_idempotently() -> None:
    rows = [candle(2), candle(1)]
    async def fetch(**kwargs):
        return [rows[1], rows[0], rows[0]]
    repository = InMemoryCandleRepository()
    runtime = InMemoryRuntimeRepository()
    service = MarketBackfillService(repository, runtime, retry_initial_seconds=0, jitter=lambda: 0)
    recovery_plan = plan(NOW - timedelta(minutes=2), NOW, 2)
    source = BackfillSource("BINANCE", "binance", fetch, True)
    first = await service.execute(recovery_plan, [source], now=NOW)
    second = await service.execute(recovery_plan, [source], now=NOW)
    assert first.candles_recovered == 2 and first.database_writes == 2
    assert second.database_writes == 0
    assert len(runtime.provenance) == 1


async def test_conflicting_trusted_candle_is_not_overwritten() -> None:
    class OverlapRepository(InMemoryCandleRepository):
        async def get_range(self, *args, **kwargs):
            # Simulates a persisted cursor lagging behind an already trusted row.
            return []
    repository = OverlapRepository()
    await repository.upsert(candle(1, close="100"))
    async def fetch(**kwargs):
        return [candle(1, close="102")]
    service = MarketBackfillService(repository, InMemoryRuntimeRepository())
    result = await service.execute(
        plan(NOW - timedelta(minutes=1), NOW, 1),
        [BackfillSource("BINANCE", "binance", fetch, True)], now=NOW,
    )
    stored = await repository.get_last_closed(Symbol.BTC_USDT, Timeframe.ONE_MINUTE, source="binance")
    assert result.status == "CONFLICT"
    assert stored is not None and str(stored.close) == "100"


async def test_future_or_outside_boundary_is_rejected() -> None:
    async def fetch(**kwargs):
        return [candle(0)]
    result = await MarketBackfillService(
        InMemoryCandleRepository(), InMemoryRuntimeRepository()
    ).execute(
        plan(NOW - timedelta(minutes=1), NOW, 1),
        [BackfillSource("BINANCE", "binance", fetch, True)], now=NOW,
    )
    assert result.status == "CONFLICT"
    assert "outside_requested_boundary" in result.conflicts[0]


async def test_rate_limit_retry_is_bounded() -> None:
    calls = 0
    class Response:
        status_code = 429
    class RateLimit(Exception):
        response = Response()
    async def fetch(**kwargs):
        nonlocal calls
        calls += 1
        if calls < 3:
            raise RateLimit()
        return [candle(1)]
    result = await MarketBackfillService(
        InMemoryCandleRepository(), InMemoryRuntimeRepository(),
        max_retries=2, retry_initial_seconds=0, jitter=lambda: 0,
    ).execute(
        plan(NOW - timedelta(minutes=1), NOW, 1),
        [BackfillSource("BINANCE", "binance", fetch, True)], now=NOW,
    )
    assert result.retries == 2
    assert result.rate_limit_events == 2
    assert result.api_requests == 3


def test_worker_bound_is_hard_limited() -> None:
    with pytest.raises(ValueError):
        MarketBackfillService(InMemoryCandleRepository(), InMemoryRuntimeRepository(), max_workers=3)


async def test_forming_candle_can_be_monotonically_closed_by_backfill() -> None:
    repository = InMemoryCandleRepository()
    forming = candle(1).model_copy(update={"is_closed": False, "close": 100})
    await repository.upsert(forming)
    async def fetch(**kwargs):
        return [candle(1, close="102")]
    result = await MarketBackfillService(repository, InMemoryRuntimeRepository()).execute(
        plan(NOW - timedelta(minutes=1), NOW, 1),
        [BackfillSource("BINANCE", "binance", fetch, True)], now=NOW,
    )
    stored = await repository.get_last_closed(Symbol.BTC_USDT, Timeframe.ONE_MINUTE, source="binance")
    assert result.status == "COMPLETE"
    assert stored is not None and stored.is_closed and str(stored.close) == "102"
