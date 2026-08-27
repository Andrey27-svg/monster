from __future__ import annotations

from decimal import Decimal

from monster.experiment.models import LifeState, SurvivalPolicy, SurvivalResult


def evaluate_survival(
    equity_rub: Decimal, policy: SurvivalPolicy = SurvivalPolicy()
) -> SurvivalResult:
    ratio = equity_rub / policy.conceptual_starting_life_rub
    if ratio <= policy.ruin_equity_ratio:
        state = LifeState.DEAD
    elif ratio <= policy.critical_equity_ratio:
        state = LifeState.CRITICAL
    elif ratio <= policy.survival_equity_ratio:
        state = LifeState.SURVIVAL
    elif ratio <= policy.defensive_equity_ratio:
        state = LifeState.DEFENSIVE
    elif ratio <= policy.caution_equity_ratio:
        state = LifeState.CAUTION
    else:
        state = LifeState.HEALTHY
    return SurvivalResult(
        state=state,
        equity_rub=equity_rub,
        equity_ratio=ratio,
        ruin_threshold_rub=(
            policy.conceptual_starting_life_rub * policy.ruin_equity_ratio
        ),
        changes_risk_policy=False,
    )
