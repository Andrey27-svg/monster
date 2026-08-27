from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from datetime import timedelta
import asyncio

from sqlalchemy.ext.asyncio import create_async_engine

from monster.market.models import Candle, MarketEvent, Symbol, Timeframe
from monster.market.provider import MarketDataProvider
from monster.market.repository import InMemoryCandleRepository
from monster.replay.source import HistoricalCandleImporter
from monster.storage.candles import SQLAlchemyCandleRepository
from monster.storage.database import Base, create_session_factory
from monster.storage.models import OHLCVCandle  # noqa: F401
from tests.replay.helpers import START, make_replay_candles, make_replay_config


class FakeHistoricalProvider(MarketDataProvider):
    def __init__(self, candles: list[Candle]) -> None:
        self.candles = candles
        self.calls = 0

    async def stream(self, symbols: Sequence[Symbol]) -> AsyncIterator[MarketEvent]:
        if False:
            yield self.candles[0]

    async def fetch_candles(
        self,
        symbol: Symbol,
        timeframe: Timeframe,
        *,
        limit: int,
        start_time=None,
        end_time=None,
    ) -> list[Candle]:
        self.calls += 1
        return [
            candle
            for candle in self.candles
            if candle.symbol is symbol
            and (start_time is None or candle.open_time >= start_time)
            and (end_time is None or candle.open_time <= end_time)
        ][:limit]


async def test_historical_import_is_paginated_and_idempotent() -> None:
    config = make_replay_config(minutes=5)
    candles = make_replay_candles(config)
    provider = FakeHistoricalProvider(candles)
    repository = InMemoryCandleRepository()
    importer = HistoricalCandleImporter(
        provider,
        repository,
        page_limit=20,
        request_delay_seconds=0,
    )

    first = await importer.import_range(
        [Symbol.BTC_USDT],
        start_time=config.warmup_start,
        end_time=config.end_time,
    )
    second = await importer.import_range(
        [Symbol.BTC_USDT],
        start_time=config.warmup_start,
        end_time=config.end_time,
    )
    stored = await repository.get_range(
        Symbol.BTC_USDT,
        Timeframe.ONE_MINUTE,
        start_time=config.warmup_start,
        end_time=config.end_time,
        source="binance_rest_history",
    )

    assert first[Symbol.BTC_USDT] == len(candles)
    assert second[Symbol.BTC_USDT] == len(candles)
    assert len(stored) == len(candles)
    assert provider.calls >= 8


async def test_two_overlapping_importers_complete_without_duplicate_candles() -> None:
    config = make_replay_config(minutes=5)
    candles = make_replay_candles(config)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    repository = SQLAlchemyCandleRepository(create_session_factory(engine))
    first = HistoricalCandleImporter(
        FakeHistoricalProvider(candles), repository, page_limit=20,
        request_delay_seconds=0,
    )
    second = HistoricalCandleImporter(
        FakeHistoricalProvider(candles), repository, page_limit=20,
        request_delay_seconds=0,
    )
    try:
        await asyncio.gather(
            first.import_range(
                [Symbol.BTC_USDT], start_time=config.warmup_start,
                end_time=config.end_time,
            ),
            second.import_range(
                [Symbol.BTC_USDT], start_time=config.warmup_start,
                end_time=config.end_time,
            ),
        )
        stored = await repository.get_range(
            Symbol.BTC_USDT, Timeframe.ONE_MINUTE,
            start_time=config.warmup_start, end_time=config.end_time,
            source="binance_rest_history",
        )
        assert len(stored) == len(candles)
        assert len({candle.open_time for candle in stored}) == len(candles)
        assert all(candle.is_closed for candle in stored)
    finally:
        await engine.dispose()


async def test_backfill_resume_skips_complete_pages_and_reports_progress() -> None:
    config = make_replay_config(minutes=5)
    candles = make_replay_candles(config)
    repository = InMemoryCandleRepository()
    partial_provider = FakeHistoricalProvider(candles[:40])
    importer = HistoricalCandleImporter(
        partial_provider, repository, page_limit=20, request_delay_seconds=0
    )
    await importer.import_range(
        [Symbol.BTC_USDT],
        start_time=config.warmup_start,
        end_time=config.end_time,
    )

    progress = []
    resumed_provider = FakeHistoricalProvider(candles)
    resumed = HistoricalCandleImporter(
        resumed_provider, repository, page_limit=20, request_delay_seconds=0
    )
    counts = await resumed.import_range(
        [Symbol.BTC_USDT],
        start_time=config.warmup_start,
        end_time=config.end_time,
        resume=True,
        progress_callback=progress.append,
    )
    stored = await repository.get_range(
        Symbol.BTC_USDT,
        Timeframe.ONE_MINUTE,
        start_time=config.warmup_start,
        end_time=config.end_time,
        source="binance_rest_history",
    )

    assert counts[Symbol.BTC_USDT] == len(candles) - 40
    assert resumed_provider.calls == 2
    assert len(stored) == len(candles)
    assert progress[-1].completed is True
    assert progress[-1].candles_reused == 40
    assert progress[-1].candles_written == len(candles) - 40

    no_op_provider = FakeHistoricalProvider(candles)
    no_op = HistoricalCandleImporter(
        no_op_provider, repository, page_limit=20, request_delay_seconds=0
    )
    assert (
        await no_op.import_range(
            [Symbol.BTC_USDT],
            start_time=config.warmup_start,
            end_time=config.end_time,
            resume=True,
        )
    )[Symbol.BTC_USDT] == 0
    assert no_op_provider.calls == 0
