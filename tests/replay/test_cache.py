from __future__ import annotations

from monster.features.calculator import FeatureCalculator
from monster.replay.cache import ReplaySnapshotCache
from monster.replay.clock import SimulationClock
from monster.replay.engine import ReplayEngine
from monster.replay.source import ReplayDataset
from monster.scanner.scoring import OpportunityScorer, ScannerThresholds
from monster.scanner.service import ScannerService
from tests.replay.helpers import make_replay_candles, make_replay_config


def _engine(config, dataset, cache, *, scanner=None):
    return ReplayEngine(
        dataset,
        SimulationClock(start_time=config.start_time, end_time=config.end_time),
        FeatureCalculator(),
        scanner or ScannerService(OpportunityScorer()),
        history_limit=config.warmup_candles,
        snapshot_cache=cache,
    )


async def test_feature_and_scanner_snapshot_cache_hits_are_exact_and_immutable() -> None:
    config = make_replay_config(minutes=2)
    dataset = ReplayDataset(config, {config.symbols[0]: make_replay_candles(config)})
    cache = ReplaySnapshotCache(max_entries=4)
    first = _engine(config, dataset, cache)
    second = _engine(config, dataset, cache)

    first_step = await first.advance()
    second_step = await second.advance()

    assert second_step is first_step
    assert second_step.features == first_step.features
    assert second_step.scanner == first_step.scanner
    assert cache.stats.hits == 1
    assert cache.stats.feature_calculations == 1
    assert cache.stats.scanner_calculations == 1
    assert first_step.model_config["frozen"] is True


async def test_cache_key_separates_scanner_configurations() -> None:
    config = make_replay_config(minutes=1)
    dataset = ReplayDataset(config, {config.symbols[0]: make_replay_candles(config)})
    cache = ReplaySnapshotCache(max_entries=4)
    default_engine = _engine(config, dataset, cache)
    different_engine = _engine(
        config,
        dataset,
        cache,
        scanner=ScannerService(
            OpportunityScorer(
                ScannerThresholds(quiet_max=10, normal_max=20, interesting_max=30)
            )
        ),
    )

    await default_engine.advance()
    await different_engine.advance()

    assert cache.stats.hits == 0
    assert cache.stats.misses == 2
    assert cache.stats.scanner_calculations == 2


async def test_cache_is_bounded_and_evicts_lru_entries() -> None:
    config = make_replay_config(minutes=3)
    dataset = ReplayDataset(config, {config.symbols[0]: make_replay_candles(config)})
    cache = ReplaySnapshotCache(max_entries=2)
    engine = _engine(config, dataset, cache)

    await engine.advance()
    await engine.advance()
    await engine.advance()

    assert cache.stats.current_entries == 2
    assert cache.stats.peak_entries == 2
    assert cache.stats.evictions == 1
    assert cache.stats.estimated_memory_bytes > 0

