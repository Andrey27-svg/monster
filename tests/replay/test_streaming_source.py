from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from monster.features.calculator import FeatureCalculator
from monster.market.models import Symbol
from monster.market.repository import InMemoryCandleRepository
from monster.replay.manifest import manifest_identity_fingerprint
from monster.replay.manifest import candles_fingerprint
from monster.replay.session import ReplaySession
from monster.replay.source import InMemoryHistoricalMarketDataSource, ReplayDataset
from monster.replay.streaming import (
    DatasetMutationError,
    StreamingSQLHistoricalMarketDataSource,
    StreamingSQLReplayDataset,
)
from monster.scanner.scoring import OpportunityScorer
from monster.scanner.service import ScannerService
from tests.replay.helpers import make_replay_candles, make_replay_config


async def populated_repository(config):
    repository = InMemoryCandleRepository()
    values = {}
    for index, symbol in enumerate(config.symbols, start=1):
        candles = make_replay_candles(
            config, symbol=symbol, slope=Decimal(index)
        )
        values[symbol] = candles
        for candle in reversed(candles):
            await repository.upsert(candle)
    return repository, values


async def test_materialized_and_streaming_have_exact_market_steps() -> None:
    config = make_replay_config(
        symbols=(Symbol.BTC_USDT, Symbol.ETH_USDT), minutes=25
    )
    repository, values = await populated_repository(config)
    materialized = ReplayDataset(config, values)
    streaming = await StreamingSQLHistoricalMarketDataSource(
        repository, chunk_minutes=7
    ).load(config)

    assert streaming.fingerprint == materialized.fingerprint
    current = config.start_time
    while current <= config.end_time:
        await materialized.prepare(as_of=current, history_limit=config.warmup_candles)
        await streaming.prepare(as_of=current, history_limit=config.warmup_candles)
        for symbol in config.symbols:
            streamed = streaming.visible_candles(
                symbol, as_of=current, limit=config.warmup_candles
            )
            reference = materialized.visible_candles(
                symbol, as_of=current, limit=config.warmup_candles
            )
            assert candles_fingerprint(streamed) == candles_fingerprint(reference)
        current += config.step


async def test_streaming_replay_features_and_scanner_equal_reference() -> None:
    config = make_replay_config(
        symbols=(Symbol.BTC_USDT, Symbol.ETH_USDT), minutes=4
    )
    repository, values = await populated_repository(config)
    scanner = ScannerService(OpportunityScorer())
    materialized = await ReplaySession.create(
        config=config,
        source=InMemoryHistoricalMarketDataSource(values),
        calculator=FeatureCalculator(),
        scanner=scanner,
        replay_session_id="00000000-0000-0000-0000-000000006701",
    )
    streaming = await ReplaySession.create(
        config=config,
        source=StreamingSQLHistoricalMarketDataSource(repository, chunk_minutes=2),
        calculator=FeatureCalculator(),
        scanner=scanner,
        replay_session_id="00000000-0000-0000-0000-000000006702",
    )
    while not materialized.engine.clock.finished:
        reference_step = await materialized.advance()
        streaming_step = await streaming.advance()
        assert streaming_step == reference_step
    assert (await streaming.account()).equity == (await materialized.account()).equity


async def test_window_is_bounded_and_old_chunks_are_released() -> None:
    config = make_replay_config(minutes=90)
    repository, _ = await populated_repository(config)
    dataset = await StreamingSQLHistoricalMarketDataSource(
        repository, chunk_minutes=10
    ).load(config)
    for minute in range(91):
        await dataset.prepare(
            as_of=config.start_time + timedelta(minutes=minute),
            history_limit=config.warmup_candles,
        )
    telemetry = dataset.telemetry
    assert telemetry.chunks_released > 0
    assert telemetry.peak_resident_candles <= config.warmup_candles + 20
    assert telemetry.resident_candles < dataset.manifest.candle_count


async def test_no_future_candle_visible_across_chunk_boundary() -> None:
    config = make_replay_config(minutes=10)
    repository, _ = await populated_repository(config)
    dataset = await StreamingSQLHistoricalMarketDataSource(
        repository, chunk_minutes=3
    ).load(config)
    cutoff = config.start_time + timedelta(minutes=2)
    await dataset.prepare(as_of=cutoff, history_limit=config.warmup_candles)
    visible = dataset.visible_candles(Symbol.BTC_USDT, as_of=cutoff)
    assert all(candle.close_time <= cutoff for candle in visible)
    with pytest.raises(RuntimeError, match="prepared"):
        dataset.visible_candles(
            Symbol.BTC_USDT, as_of=cutoff + timedelta(minutes=1)
        )


async def test_gap_across_chunk_boundary_is_reported_with_missing_range() -> None:
    config = make_replay_config(minutes=4)
    repository, values = await populated_repository(config)
    missing = values[Symbol.BTC_USDT][7]
    repository._candles.pop(  # noqa: SLF001 - intentional corruption fixture
        (missing.symbol, missing.timeframe, missing.open_time, missing.source)
    )
    dataset = await StreamingSQLHistoricalMarketDataSource(
        repository, strict=False, chunk_minutes=7
    ).load(config)
    symbol = dataset.manifest.symbols[0]
    assert dataset.integrity.valid is False
    assert "range_not_ready" in dataset.integrity.issues
    assert symbol.missing_ranges == (
        symbol.missing_ranges[0].model_copy(
            update={
                "start_time": missing.open_time,
                "end_time": missing.open_time + config.timeframe.duration,
            }
        ),
    )


async def test_manifest_is_deterministic_and_candle_change_is_detected() -> None:
    config = make_replay_config(minutes=5)
    repository, values = await populated_repository(config)
    first = await StreamingSQLHistoricalMarketDataSource(
        repository, chunk_minutes=4
    ).load(config)
    second = await StreamingSQLHistoricalMarketDataSource(
        repository, chunk_minutes=4
    ).load(config)
    assert first.manifest == second.manifest

    original = values[Symbol.BTC_USDT][-1]
    changed = original.model_copy(
        update={
            "close": original.close + Decimal("0.5"),
            "high": original.high + Decimal("0.5"),
        }
    )
    await repository.upsert(changed)
    with pytest.raises(DatasetMutationError, match="fingerprint"):
        await first.prepare(as_of=config.end_time, history_limit=config.warmup_candles)


async def test_forged_manifest_is_rejected() -> None:
    config = make_replay_config(minutes=2)
    repository, _ = await populated_repository(config)
    dataset = await StreamingSQLHistoricalMarketDataSource(
        repository, chunk_minutes=2
    ).load(config)
    forged = dataset.manifest.model_copy(update={"manifest_fingerprint": "0" * 64})
    assert manifest_identity_fingerprint(
        config=config,
        symbols=forged.symbols,
        aggregate_fingerprint=forged.aggregate_fingerprint,
    ) != forged.manifest_fingerprint
    with pytest.raises(DatasetMutationError, match="manifest"):
        StreamingSQLReplayDataset(
            config=config,
            repository=repository,
            manifest=forged,
            integrity=dataset.integrity,
            boundary_candles={},
            chunk_minutes=2,
            max_cached_chunks=4,
        )


async def test_multi_symbol_sql_order_is_time_then_config_order() -> None:
    config = make_replay_config(
        symbols=(Symbol.ETH_USDT, Symbol.BTC_USDT), minutes=2
    )
    repository, _ = await populated_repository(config)
    rows = await repository.get_multi_range(
        config.symbols,
        config.timeframe,
        start_time=config.start_time,
        end_time=config.end_time,
        source=config.source,
    )
    assert [row.symbol for row in rows[:2]] == list(config.symbols)
    assert rows == sorted(
        rows,
        key=lambda row: (row.open_time, config.symbols.index(row.symbol), row.source),
    )
