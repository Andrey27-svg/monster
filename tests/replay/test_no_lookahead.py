from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from monster.features.calculator import FeatureCalculator
from monster.market.models import Symbol
from monster.replay.clock import SimulationClock
from monster.replay.engine import CandleHistoricalExecutionModel, ReplayEngine
from monster.replay.models import ExecutionAssumptions
from monster.replay.source import ReplayDataset
from monster.scanner.scoring import OpportunityScorer
from monster.scanner.service import ScannerService
from tests.replay.helpers import make_replay_candles, make_replay_config


def _engine(config, candles):
    return ReplayEngine(
        ReplayDataset(config, {Symbol.BTC_USDT: candles}),
        SimulationClock(start_time=config.start_time, end_time=config.end_time),
        FeatureCalculator(),
        ScannerService(OpportunityScorer()),
        history_limit=config.warmup_candles,
    )


def test_future_mutation_does_not_change_historical_feature_or_scan() -> None:
    config = make_replay_config(minutes=4)
    original = make_replay_candles(config)
    changed = list(original)
    future_index = config.warmup_candles + 3
    changed[future_index] = changed[future_index].model_copy(
        update={"close": Decimal("9999"), "high": Decimal("10000")}
    )
    first = _engine(config, original)
    second = _engine(config, changed)
    first.clock.advance()
    second.clock.advance()

    first_step = first.snapshot()
    second_step = second.snapshot()

    assert first_step.features == second_step.features
    assert first_step.scanner == second_step.scanner


def test_historical_execution_never_uses_candle_high_or_low() -> None:
    config = make_replay_config(minutes=1)
    candle = make_replay_candles(config)[-1]
    extreme = candle.model_copy(
        update={"high": candle.high * Decimal("100"), "low": Decimal("0.01")}
    )
    model = CandleHistoricalExecutionModel(ExecutionAssumptions())
    converter = __import__(
        "monster.paper.execution", fromlist=["FixedRubUsdtConverter"]
    ).FixedRubUsdtConverter(Decimal("80"))

    first = model.open_execution(
        command_id="one",
        candle=candle,
        as_of=config.end_time,
        notional_rub=Decimal("100"),
        converter=converter,
        thesis_id=None,
    )
    second = model.open_execution(
        command_id="two",
        candle=extreme,
        as_of=config.end_time,
        notional_rub=Decimal("100"),
        converter=converter,
        thesis_id=None,
    )

    assert first.execution_price_usdt == second.execution_price_usdt
    assert first.quantity == second.quantity
    assert first.execution_data_source == "HISTORICAL_APPROX_EXECUTION"
    assert first.best_bid is None and first.best_ask is None
    assert first.execution_snapshot_timestamp <= config.end_time


def test_dataset_bounds_hide_all_candles_after_simulation_time() -> None:
    config = make_replay_config(minutes=4)
    dataset = ReplayDataset(config, {Symbol.BTC_USDT: make_replay_candles(config)})
    cutoff = config.start_time + timedelta(minutes=2)

    assert all(
        candle.close_time <= cutoff
        for candle in dataset.visible_candles(Symbol.BTC_USDT, as_of=cutoff)
    )
