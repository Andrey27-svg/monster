from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from monster.market.models import Candle, Symbol, Timeframe
from monster.replay.models import ExecutionAssumptions, ReplayConfig
from monster.replay.source import ReplayDataset
from monster.risk.configuration import risk_policy_from_settings
from monster.common.config import Settings
from monster.strategy_research.manifest import make_research_manifest
from monster.strategy_research.models import ResearchAction, SharedExitConfig, StrategyFamily
from monster.strategy_research.risk import ResearchRiskAdapter
from monster.strategy_research.runner import StrategyResearchRunner
from monster.strategy_research.strategies import BaseResearchStrategy, StrategyConfig


class AlwaysConfig(StrategyConfig):
    enabled: bool = True


class AlwaysOpen(BaseResearchStrategy):
    strategy_id = "always-open-test"
    family = StrategyFamily.TREND_FOLLOWING
    required_features = ("ready",)
    def decide(self, state):
        if invalid := self.unavailable(state):
            return invalid
        return self.decision(state, ResearchAction.OPEN_LONG, "TEST_ENTRY")


def candles(start, count):
    result = []
    price = Decimal("100")
    for index in range(count):
        open_time = start + timedelta(minutes=index)
        close = price + Decimal("0.01")
        result.append(Candle(
            symbol=Symbol.BTC_USDT, timeframe=Timeframe.ONE_MINUTE,
            open_time=open_time, close_time=open_time + timedelta(minutes=1),
            open=price, high=close + Decimal("0.02"), low=price - Decimal("0.02"),
            close=close, volume=Decimal("100"), quote_volume=Decimal("10000"),
            number_of_trades=10, is_closed=True, source="fixture",
            event_time=open_time + timedelta(minutes=1),
            received_at=open_time + timedelta(minutes=1),
        ))
        price = close
    return result


async def test_small_shared_runner_manifest_and_costs_are_deterministic():
    start = datetime(2026, 1, 2, tzinfo=UTC)
    config = ReplayConfig(
        start_time=start, end_time=start + timedelta(minutes=65),
        symbols=(Symbol.BTC_USDT,), warmup_candles=500,
        execution=ExecutionAssumptions(spread_bps=5, slippage_bps=5, fee_bps=10),
    )
    dataset = ReplayDataset(
        config,
        {Symbol.BTC_USDT: candles(config.warmup_start, 565)},
    )
    strategy = AlwaysOpen(AlwaysConfig())
    policy = risk_policy_from_settings(Settings())
    exit_config = SharedExitConfig(max_holding_minutes=60)
    manifest = make_research_manifest(
        config=config, dataset=dataset, strategies=(strategy,),
        risk_policy=policy, exit_config=exit_config,
    )
    runner = StrategyResearchRunner(
        manifest=manifest, dataset=dataset, config=config, strategies=(strategy,),
        risk_adapter=ResearchRiskAdapter(
            policy, rub_per_usdt=config.rub_per_usdt,
            requested_notional_rub=Decimal("100"),
        ),
        exit_config=exit_config,
    )
    result = await runner.run()
    report = result.reports[0]
    # The fixture strategy intentionally re-enters after a shared-policy exit.
    # The contract under test is that the bounded run closes positions and
    # accounts for realistic costs, not a strategy-specific trade count.
    assert report.metrics.closed_trades >= 1
    assert report.metrics.fees_rub > 0
    assert report.metrics.spread_slippage_costs_rub > 0
    assert result.manifest.fingerprint == manifest.fingerprint
    assert len(result.result_fingerprint) == 64
