from __future__ import annotations

from decimal import Decimal

from monster.experiment.models import (
    AggregateReport,
    FitnessPolicy,
    FitnessResult,
    IntegrityDisposition,
    IntegrityResult,
    LifeState,
    SurvivalResult,
)


ZERO = Decimal("0")


def evaluate_fitness(
    report: AggregateReport,
    integrity: IntegrityResult,
    survival: SurvivalResult,
    policy: FitnessPolicy = FitnessPolicy(),
) -> FitnessResult:
    average_return = report.average_return or ZERO
    worst_drawdown = report.worst_max_drawdown_pct or ZERO
    instability = report.return_standard_deviation or ZERO
    turnover_penalty = report.turnover_ratio or ZERO
    cost_penalty = report.cost_ratio or ZERO
    ruin_penalty = Decimal("1") if survival.state is LifeState.DEAD else ZERO
    integrity_penalty = integrity.penalty
    survival_score = max(ZERO, survival.equity_ratio)
    disqualified = integrity.disposition is IntegrityDisposition.DISQUALIFIED
    total = None
    if not disqualified:
        total = (
            average_return * policy.return_weight
            - worst_drawdown * policy.drawdown_penalty_weight
            - ruin_penalty * policy.ruin_penalty_weight
            - instability * policy.instability_penalty_weight
            - turnover_penalty * policy.turnover_penalty_weight
            - cost_penalty * policy.cost_penalty_weight
            - integrity_penalty * policy.integrity_penalty_weight
            + survival_score * policy.survival_weight
        )
    return FitnessResult(
        policy_version=policy.version,
        total_score=total,
        return_score=average_return,
        drawdown_penalty=worst_drawdown,
        ruin_penalty=ruin_penalty,
        instability_penalty=instability,
        turnover_penalty=turnover_penalty,
        cost_penalty=cost_penalty,
        integrity_penalty=integrity_penalty,
        survival_score=survival_score,
        disqualified=disqualified,
        raw_metrics=report,
    )
