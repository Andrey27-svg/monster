from __future__ import annotations

from datetime import timedelta

from monster.decision.models import DecisionContext
from monster.decision.policy import BaselineDecisionPolicy
from monster.features.calculator import FeatureCalculator
from monster.market.models import Symbol, Timeframe
from monster.scanner.scoring import OpportunityScorer
from tests.features.helpers import make_feature_candles


def test_future_candle_mutation_does_not_change_historical_decision() -> None:
    candles = make_feature_candles(70, symbol=Symbol.SOL_USDT)
    cutoff = candles[60].close_time
    calculator = FeatureCalculator(max_age_seconds=120)

    def decide(values):
        snapshot = calculator.calculate(
            values,
            symbol=Symbol.SOL_USDT,
            timeframe=Timeframe.ONE_MINUTE,
            as_of=cutoff,
            now=cutoff,
        )
        scan = OpportunityScorer().score(snapshot)
        return BaselineDecisionPolicy().decide(
            DecisionContext(
                symbol=Symbol.SOL_USDT,
                as_of=cutoff,
                current_price=str(snapshot.features.market_structure.current_close),
                feature_snapshot=snapshot,
                scan_result=scan,
                market_is_fresh=True,
                market_age_seconds=0,
            )
        )

    original = decide(candles)
    changed = list(candles)
    changed[-1] = changed[-1].model_copy(
        update={
            "close": changed[-1].close * 100,
            "high": changed[-1].high * 100,
        }
    )
    recalculated = decide(changed)

    assert changed[-1].close_time > cutoff + timedelta(minutes=1)
    assert recalculated == original
