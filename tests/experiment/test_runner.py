from __future__ import annotations

import pytest

from monster.experiment.models import ExperimentStatus
from monster.experiment.runner import ExperimentPaused
from tests.experiment.helpers import make_runner


async def test_identical_experiments_have_identical_semantic_result() -> None:
    first_runner, first_population, _, _, _ = make_runner()
    second_runner, second_population, _, _, _ = make_runner()

    first = await first_runner.run_population(first_population)
    second = await second_runner.run_population(second_population)

    first_run = first.member_results["monster-a"][0]
    second_run = second.member_results["monster-a"][0]
    assert first.result_fingerprint == second.result_fingerprint
    assert first_run.decision_sequence_fingerprint == second_run.decision_sequence_fingerprint
    assert first_run.metrics == second_run.metrics
    assert first_run.gate_diagnostics == second_run.gate_diagnostics


async def test_gate_diagnostics_explain_entry_pipeline_without_tuning() -> None:
    runner, population, _, _, _ = make_runner()
    original_config = runner.spec.strategy_config.copy()

    result = await runner.run_population(population)
    run = result.member_results["monster-a"][0]
    gates = run.gate_diagnostics

    assert gates is not None
    assert gates.evaluated_states == 6
    assert sum(gates.confirmation_distribution.values()) == 6
    assert gates.valid_open_setups >= 1
    assert gates.risk_approved + gates.risk_reduced + gates.risk_rejected >= 1
    assert "scanner_failed" not in gates.blocker_counts
    assert runner.spec.strategy_config == original_config


async def test_population_members_are_isolated_but_see_identical_market() -> None:
    runner, population, _, _, papers = make_runner(population_size=2)

    result = await runner.run_population(population)
    first = result.member_results["monster-0"][0]
    second = result.member_results["monster-1"][0]

    assert first.period.dataset_fingerprint == second.period.dataset_fingerprint
    assert first.decision_sequence_fingerprint == second.decision_sequence_fingerprint
    assert first.metrics == second.metrics
    assert first.replay_session_id != second.replay_session_id
    assert papers[first.replay_session_id] is not papers[second.replay_session_id]


def test_population_member_config_objects_are_not_aliased() -> None:
    _, population, _, _, _ = make_runner(population_size=2)
    first, second = population.members

    first.strategy_config["minimum_confirmations"] = 99

    assert second.strategy_config["minimum_confirmations"] != 99


async def test_duplicate_experiment_run_does_not_duplicate_trade() -> None:
    runner, population, repository, _, papers = make_runner()

    first = await runner.run_population(population)
    fill_count = sum([len(await paper.list_fills()) for paper in papers.values()])
    second = await runner.run_population(population)

    assert second.result_fingerprint == first.result_fingerprint
    assert sum([len(await paper.list_fills()) for paper in papers.values()]) == fill_count
    assert len(await repository.list_runs(runner.spec.experiment_id)) == 1


async def test_mutated_nested_member_config_is_disqualified_before_replay() -> None:
    runner, population, _, _, papers = make_runner()
    population.members[0].strategy_config["minimum_confirmations"] = 99

    result = await runner.run_population(population)
    run = result.member_results["monster-a"][0]

    assert run.status.value == "DISQUALIFIED"
    assert run.metrics is None
    assert run.replay_session_id is None
    assert papers == {}


async def test_runtime_risk_config_mismatch_is_disqualified_before_replay() -> None:
    runner, population, _, _, papers = make_runner()
    runner.risk_policy = type(runner.risk_policy)(
        runner.risk_policy.config.model_copy(
            update={"max_open_positions": runner.risk_policy.config.max_open_positions + 1}
        )
    )

    result = await runner.run_population(population)
    run = result.member_results["monster-a"][0]

    assert run.status.value == "DISQUALIFIED"
    assert run.metrics is None
    assert papers == {}


async def test_resource_pause_persists_checkpoint() -> None:
    runner, population, repository, _, _ = make_runner()
    runner.governor.request_pause()

    with pytest.raises(ExperimentPaused):
        await runner.run_population(population)

    record = await repository.get(runner.spec.experiment_id)
    assert record is not None
    assert record.status is ExperimentStatus.PAUSED
    assert record.checkpoint is not None
    assert record.checkpoint.resource is not None
    assert record.checkpoint.resource.paused_by_guard is True
