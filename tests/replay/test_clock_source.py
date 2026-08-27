from __future__ import annotations

from datetime import timedelta

import pytest

from monster.features.calculator import FeatureCalculator
from monster.market.models import Symbol
from monster.replay.clock import SimulationClock
from monster.replay.source import DatasetIntegrityError, ReplayDataset
from tests.replay.helpers import START, make_replay_candles, make_replay_config


def test_simulation_clock_advances_without_wall_clock_delay() -> None:
    clock = SimulationClock(
        start_time=START,
        end_time=START + timedelta(minutes=2),
        playback_speed=500,
    )

    assert clock.current_time == START
    assert clock.advance() == START + timedelta(minutes=1)
    assert clock.advance() == START + timedelta(minutes=2)
    assert clock.finished is True
    with pytest.raises(StopIteration):
        clock.advance()


def test_future_candle_is_inaccessible_at_cutoff() -> None:
    config = make_replay_config(minutes=3)
    dataset = ReplayDataset(
        config,
        {Symbol.BTC_USDT: make_replay_candles(config)},
    )
    cutoff = config.start_time + timedelta(minutes=1)

    visible = dataset.visible_candles(Symbol.BTC_USDT, as_of=cutoff)

    assert all(candle.close_time <= cutoff for candle in visible)
    assert len(visible) == config.warmup_candles + 1
    assert dataset.latest_visible(Symbol.BTC_USDT, as_of=cutoff) == visible[-1]


def test_warmup_is_available_but_outside_evaluation_period() -> None:
    config = make_replay_config(minutes=2)
    dataset = ReplayDataset(
        config,
        {Symbol.BTC_USDT: make_replay_candles(config)},
    )

    visible_at_start = dataset.visible_candles(
        Symbol.BTC_USDT, as_of=config.start_time
    )

    assert len(visible_at_start) == FeatureCalculator.REQUIRED_CANDLES
    assert dataset.integrity.warmup_candle_count == config.warmup_candles
    assert dataset.integrity.evaluation_candle_count == 2


@pytest.mark.parametrize("mutation, issue", [
    ("gap", "candle_gaps"),
    ("duplicate", "duplicate_candles"),
    ("ordering", "non_monotonic_sequence"),
])
def test_malformed_historical_sequence_is_rejected(mutation: str, issue: str) -> None:
    config = make_replay_config(minutes=3)
    candles = make_replay_candles(config)
    if mutation == "gap":
        candles.pop(10)
    elif mutation == "duplicate":
        candles.insert(10, candles[9])
    else:
        candles[9], candles[10] = candles[10], candles[9]

    with pytest.raises(DatasetIntegrityError) as error:
        ReplayDataset(config, {Symbol.BTC_USDT: candles})

    assert issue in error.value.report.issues


def test_insufficient_warmup_is_rejected() -> None:
    config = make_replay_config(minutes=2)
    candles = make_replay_candles(config)[10:]

    with pytest.raises(DatasetIntegrityError) as error:
        ReplayDataset(config, {Symbol.BTC_USDT: candles})

    assert "insufficient_warmup" in error.value.report.issues
