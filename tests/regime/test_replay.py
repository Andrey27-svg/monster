from __future__ import annotations

from datetime import timedelta

import pytest

from monster.market.models import Symbol
from monster.regime.replay import RegimeReplayRunner
from monster.replay.models import ReplayConfig
from monster.replay.source import ReplayDataset
from tests.regime.helpers import START, make_market


def replay_dataset():
    config = ReplayConfig(
        start_time=START + timedelta(minutes=181),
        end_time=START + timedelta(minutes=186),
        symbols=tuple(Symbol),
        warmup_candles=181,
    )
    return ReplayDataset(config, make_market(count=186), strict=True)


async def test_regime_replay_is_deterministic() -> None:
    first = await RegimeReplayRunner().run(replay_dataset())
    second = await RegimeReplayRunner().run(replay_dataset())

    assert first.completed and second.completed
    assert first.steps == second.steps == 5
    assert first.sequence_fingerprint == second.sequence_fingerprint
    assert first.regime_minutes == second.regime_minutes
    assert first.shock_minutes == second.shock_minutes


async def test_checkpoint_resume_matches_uninterrupted_sequence() -> None:
    full = await RegimeReplayRunner().run(replay_dataset())
    partial = await RegimeReplayRunner().run(replay_dataset(), max_steps=2)
    resumed = await RegimeReplayRunner().run(
        replay_dataset(), checkpoint=partial.checkpoint
    )

    assert not partial.completed
    assert resumed.completed
    assert resumed.steps == full.steps
    assert resumed.sequence_fingerprint == full.sequence_fingerprint
    assert resumed.regime_minutes == full.regime_minutes
    assert resumed.shock_minutes == full.shock_minutes


async def test_dataset_mutation_is_detected_on_resume() -> None:
    partial = await RegimeReplayRunner().run(replay_dataset(), max_steps=2)
    changed = replay_dataset()
    values = {
        symbol: list(changed.candles_for(symbol))
        for symbol in changed.config.symbols
    }
    candle = values[Symbol.ADA_USDT][10]
    values[Symbol.ADA_USDT][10] = candle.model_copy(
        update={"volume": candle.volume + 1}
    )
    mutated = ReplayDataset(changed.config, values, strict=True)

    with pytest.raises(ValueError, match="mutation"):
        await RegimeReplayRunner().run(mutated, checkpoint=partial.checkpoint)


async def test_capture_times_return_source_linked_observation() -> None:
    dataset = replay_dataset()
    captured_at = dataset.config.start_time + timedelta(minutes=2)
    report = await RegimeReplayRunner().run(
        dataset, capture_times={captured_at}
    )

    value = report.captures[captured_at]
    assert value.dataset_fingerprint == dataset.fingerprint
    assert value.manifest_fingerprint == dataset.manifest.manifest_fingerprint
