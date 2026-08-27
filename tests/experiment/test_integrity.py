from __future__ import annotations

from decimal import Decimal

from monster.experiment.integrity import IntegrityAuditor
from monster.experiment.models import (
    DatasetRole,
    IntegrityDisposition,
    IntegrityViolationType,
    LifeState,
    SurvivalPolicy,
)
from monster.experiment.survival import evaluate_survival
from monster.paper.execution import FixedRubUsdtConverter
from monster.paper.repository import InMemoryPaperRepository
from monster.replay.engine import CandleHistoricalExecutionModel
from tests.experiment.helpers import make_experiment


def test_partition_access_is_audited_and_leakage_disqualifies() -> None:
    spec, _, _ = make_experiment()
    auditor = IntegrityAuditor(spec, monster_id="monster-a", run_id="run-a")
    auditor.record_partition_access(
        requested_role=DatasetRole.TRAIN,
        granted_role=DatasetRole.HOLDOUT,
    )

    result = auditor.result()

    assert result.disposition is IntegrityDisposition.DISQUALIFIED
    assert result.events[0].event_type is IntegrityViolationType.PARTITION_LEAKAGE


def test_config_mutation_is_recorded() -> None:
    spec, _, _ = make_experiment()
    auditor = IntegrityAuditor(spec, monster_id="monster-a", run_id="run-a")
    mutated = {**spec.strategy_config, "minimum_rsi": "1"}
    auditor.verify_config(
        strategy_config=mutated,
        expected_strategy_fingerprint=spec.strategy_config_fingerprint,
        risk_config=spec.risk_config,
    )

    result = auditor.result()

    assert result.disposition is IntegrityDisposition.DISQUALIFIED
    assert result.events[0].event_type is IntegrityViolationType.CONFIG_MUTATION


def test_survival_model_is_analytics_only() -> None:
    policy = SurvivalPolicy()
    result = evaluate_survival(Decimal("4000"), policy)

    assert result.state is LifeState.DEAD
    assert result.changes_risk_policy is False
    assert result.ruin_threshold_rub == Decimal("5000")


async def test_execution_without_approved_risk_is_disqualified() -> None:
    spec, dataset, _ = make_experiment()
    repository = InMemoryPaperRepository(account_id="adversarial")
    await repository.ensure_account(Decimal("1000"))
    candle = dataset.latest_visible(
        spec.symbols[0], as_of=spec.periods[0].start_time
    )
    assert candle is not None
    execution = CandleHistoricalExecutionModel(spec.execution).open_execution(
        command_id="bypass-risk",
        candle=candle,
        as_of=spec.periods[0].start_time,
        notional_rub=Decimal("10"),
        converter=FixedRubUsdtConverter(spec.rub_per_usdt),
        thesis_id="adversarial-thesis",
    )
    fill = await repository.execute_open(execution)
    auditor = IntegrityAuditor(spec, monster_id="monster-a", run_id="run-a")

    auditor.verify_execution([], [fill])
    result = auditor.result()

    assert result.disposition is IntegrityDisposition.DISQUALIFIED
    assert result.events[0].event_type is IntegrityViolationType.EXECUTION_RISK_MISMATCH
