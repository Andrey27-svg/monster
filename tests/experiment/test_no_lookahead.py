from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from monster.features.calculator import FeatureCalculator
from monster.replay.source import ReplayDataset
from tests.replay.helpers import make_replay_candles, make_replay_config


def test_future_candle_mutation_does_not_change_historical_snapshot() -> None:
    config = make_replay_config(minutes=6)
    original = make_replay_candles(config)
    changed = list(original)
    changed[-1] = changed[-1].model_copy(
        update={
            "close": changed[-1].close * Decimal("10"),
            "high": changed[-1].high * Decimal("10"),
        }
    )
    first = ReplayDataset(config, {config.symbols[0]: original})
    second = ReplayDataset(config, {config.symbols[0]: changed})
    as_of = config.start_time + timedelta(minutes=2)
    calculator = FeatureCalculator()

    first_snapshot = calculator.calculate(
        first.visible_candles(config.symbols[0], as_of=as_of),
        symbol=config.symbols[0],
        timeframe=config.timeframe,
        as_of=as_of,
        now=as_of,
    )
    second_snapshot = calculator.calculate(
        second.visible_candles(config.symbols[0], as_of=as_of),
        symbol=config.symbols[0],
        timeframe=config.timeframe,
        as_of=as_of,
        now=as_of,
    )

    assert first_snapshot == second_snapshot
