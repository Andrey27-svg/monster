from __future__ import annotations

import pytest
from decimal import Decimal

from monster.experiment.models import (
    IntegrityViolationType,
    RunProgressState,
    RunStatus,
    make_run_checkpoint,
)
from monster.experiment.resource import ResourceGovernor
from monster.experiment.runner import ExperimentPaused
from monster.market.repository import InMemoryCandleRepository
from monster.replay.streaming import (
    DatasetMutationError,
    StreamingSQLHistoricalMarketDataSource,
)
from tests.experiment.helpers import make_runner


async def make_streaming_runner(
    *, minutes: int, chunk_minutes: int = 3, population_size: int = 1
):
    runner, population, experiments, decisions, papers = make_runner(
        minutes=minutes, population_size=population_size
    )
    period = runner.spec.periods[0]
    original = runner.datasets[period.period_id]
    repository = InMemoryCandleRepository()
    for symbol in runner.spec.symbols:
        for candle in original.candles_for(symbol):
            await repository.upsert(candle)
    config = runner._replay_config(period)
    dataset = await StreamingSQLHistoricalMarketDataSource(
        repository, chunk_minutes=chunk_minutes
    ).load(config)
    runner.datasets = {period.period_id: dataset}
    runner._validate_datasets()
    return runner, population, experiments, decisions, papers


async def test_active_progress_persists_and_completes() -> None:
    runner, population, repository, _, _ = make_runner(minutes=6)

    result = await runner.run_population(population)
    run = result.member_results["monster-a"][0]
    progress = await repository.get_progress(run.run_id)

    assert progress is not None
    assert progress.state is RunProgressState.COMPLETED
    assert progress.completed_steps == progress.total_steps == 6
    assert progress.progress_pct == 100
    assert progress.latest_checkpoint is not None
    assert progress.latest_checkpoint.completed_steps == 6


async def test_mid_run_pause_resume_equals_continuous_and_is_idempotent() -> None:
    continuous_runner, population, _, continuous_decisions, continuous_papers = (
        make_runner(minutes=8)
    )
    continuous = await continuous_runner.run_population(population)

    paused_runner, paused_population, repository, paused_decisions, paused_papers = (
        make_runner(minutes=8)
    )

    async def pause_at_step_three(step) -> None:
        if step.step_number == 3:
            paused_runner.governor.request_pause()

    paused_runner._run_step_hook = pause_at_step_three
    with pytest.raises(ExperimentPaused):
        await paused_runner.run_population(paused_population)

    paused_run = (await repository.list_runs(paused_runner.spec.experiment_id))[0]
    paused_progress = await repository.get_progress(paused_run.run_id)
    assert paused_run.status is RunStatus.PAUSED
    assert paused_progress is not None
    assert paused_progress.state is RunProgressState.PAUSED
    assert paused_progress.completed_steps == 3

    paused_runner._run_step_hook = None
    paused_runner.governor = ResourceGovernor(paused_runner.spec.resource_policy)
    resumed = await paused_runner.run_population(paused_population)
    repeated = await paused_runner.run_population(paused_population)

    expected = continuous.member_results["monster-a"][0]
    actual = resumed.member_results["monster-a"][0]
    assert actual.metrics == expected.metrics
    assert actual.gate_diagnostics == expected.gate_diagnostics
    assert actual.decision_sequence_fingerprint == expected.decision_sequence_fingerprint
    assert actual.result_fingerprint == expected.result_fingerprint
    actual_fills = await paused_papers[actual.replay_session_id].list_fills()
    expected_fills = await continuous_papers[expected.replay_session_id].list_fills()
    assert [
        fill.model_dump(exclude={"transaction_id", "position_id"})
        for fill in actual_fills
    ] == [
        fill.model_dump(exclude={"transaction_id", "position_id"})
        for fill in expected_fills
    ]
    assert repeated.result_fingerprint == resumed.result_fingerprint
    assert len(await paused_decisions.list_decisions(actual.replay_session_id)) == len(
        await continuous_decisions.list_decisions(expected.replay_session_id)
    )
    assert len(await paused_papers[actual.replay_session_id].list_fills()) == len(
        await continuous_papers[expected.replay_session_id].list_fills()
    )


async def test_resume_tolerates_progress_ahead_of_durable_checkpoint() -> None:
    runner, population, repository, _, _ = make_runner(minutes=8)

    async def pause_at_step_three(step) -> None:
        if step.step_number == 3:
            runner.governor.request_pause()

    runner._run_step_hook = pause_at_step_three
    with pytest.raises(ExperimentPaused):
        await runner.run_population(population)
    run = (await repository.list_runs(runner.spec.experiment_id))[0]
    progress = await repository.get_progress(run.run_id)
    assert progress is not None and progress.latest_checkpoint is not None
    assert progress.latest_checkpoint.completed_steps == 3
    await repository.save_progress(
        progress.model_copy(
            update={
                "state": RunProgressState.RUNNING,
                "completed_steps": 4,
                "progress_pct": Decimal("50"),
                "estimated_remaining_steps": 4,
            }
        )
    )

    runner._run_step_hook = None
    runner.governor = ResourceGovernor(runner.spec.resource_policy)
    result = await runner.run_population(population)
    resumed = result.member_results["monster-a"][0]
    final_progress = await repository.get_progress(run.run_id)

    assert resumed.status is RunStatus.COMPLETED
    assert final_progress is not None
    assert final_progress.completed_steps == final_progress.total_steps == 8


async def test_corrupted_checkpoint_is_persistently_disqualified() -> None:
    runner, population, repository, _, _ = make_runner(minutes=8)

    async def pause_at_step_two(step) -> None:
        if step.step_number == 2:
            runner.governor.request_pause()

    runner._run_step_hook = pause_at_step_two
    with pytest.raises(ExperimentPaused):
        await runner.run_population(population)
    run = (await repository.list_runs(runner.spec.experiment_id))[0]
    progress = await repository.get_progress(run.run_id)
    assert progress is not None and progress.latest_checkpoint is not None
    forged = progress.latest_checkpoint.model_copy(
        update={"dataset_fingerprint": "f" * 64}
    )
    await repository.save_progress(
        progress.model_copy(update={"latest_checkpoint": forged})
    )

    runner._run_step_hook = None
    runner.governor = ResourceGovernor(runner.spec.resource_policy)
    result = await runner.run_population(population)
    disqualified = result.member_results["monster-a"][0]
    events = await repository.list_integrity_events(runner.spec.experiment_id)

    assert disqualified.status is RunStatus.DISQUALIFIED
    assert any(
        event.event_type is IntegrityViolationType.CHECKPOINT_TAMPERING
        for event in events
    )


async def test_shared_and_non_shared_population_results_are_identical() -> None:
    shared_runner, population, _, _, _ = make_runner(minutes=4, population_size=2)
    plain_runner, plain_population, _, _, _ = make_runner(
        minutes=4, population_size=2
    )
    plain_runner.snapshot_cache.enabled = False

    shared = await shared_runner.run_population(population)
    plain = await plain_runner.run_population(plain_population)

    assert shared.result_fingerprint == plain.result_fingerprint
    assert shared_runner.snapshot_cache.stats.hits > 0
    assert plain_runner.snapshot_cache.stats.hits == 0


async def test_streaming_checkpoint_across_chunk_resume_equals_materialized() -> None:
    reference_runner, reference_population, _, _, reference_papers = make_runner(minutes=9)
    reference = await reference_runner.run_population(reference_population)
    runner, population, repository, _, streaming_papers = await make_streaming_runner(
        minutes=9, chunk_minutes=2
    )

    async def pause_after_chunk_boundary(step) -> None:
        if step.step_number == 5:
            runner.governor.request_pause()

    runner._run_step_hook = pause_after_chunk_boundary
    with pytest.raises(ExperimentPaused):
        await runner.run_population(population)
    paused = (await repository.list_runs(runner.spec.experiment_id))[0]
    progress = await repository.get_progress(paused.run_id)
    assert progress is not None and progress.latest_checkpoint is not None
    assert progress.latest_checkpoint.source_cursor is not None
    assert (
        progress.latest_checkpoint.dataset_manifest_fingerprint
        == runner.datasets["train-1"].manifest.manifest_fingerprint
    )

    runner._run_step_hook = None
    runner.governor = ResourceGovernor(runner.spec.resource_policy)
    resumed = await runner.run_population(population)
    expected = reference.member_results["monster-a"][0]
    actual = resumed.member_results["monster-a"][0]
    assert actual.metrics == expected.metrics
    assert actual.gate_diagnostics == expected.gate_diagnostics
    assert actual.decision_sequence_fingerprint == expected.decision_sequence_fingerprint
    assert actual.result_fingerprint == expected.result_fingerprint
    assert [
        fill.model_dump(exclude={"transaction_id", "position_id"})
        for fill in await streaming_papers[actual.replay_session_id].list_fills()
    ] == [
        fill.model_dump(exclude={"transaction_id", "position_id"})
        for fill in await reference_papers[expected.replay_session_id].list_fills()
    ]


async def test_forged_streaming_cursor_is_rejected_even_with_valid_checkpoint_hash() -> None:
    runner, population, repository, _, _ = await make_streaming_runner(
        minutes=8, chunk_minutes=2
    )

    async def pause(step) -> None:
        if step.step_number == 3:
            runner.governor.request_pause()

    runner._run_step_hook = pause
    with pytest.raises(ExperimentPaused):
        await runner.run_population(population)
    run = (await repository.list_runs(runner.spec.experiment_id))[0]
    progress = await repository.get_progress(run.run_id)
    assert progress is not None and progress.latest_checkpoint is not None
    checkpoint = progress.latest_checkpoint
    assert checkpoint.source_cursor is not None
    identity = checkpoint.identity_payload()
    identity["source_cursor"] = checkpoint.source_cursor.model_copy(
        update={
            "loaded_chunk_start": (
                checkpoint.source_cursor.loaded_chunk_start
                + (
                    runner.spec.periods[0].end_time
                    - runner.spec.periods[0].start_time
                )
            )
        }
    )
    forged = make_run_checkpoint(**identity)
    await repository.save_progress(
        progress.model_copy(update={"latest_checkpoint": forged})
    )

    runner._run_step_hook = None
    runner.governor = ResourceGovernor(runner.spec.resource_policy)
    result = await runner.run_population(population)
    disqualified = result.member_results["monster-a"][0]
    assert disqualified.status is RunStatus.DISQUALIFIED


async def test_short_population_reuses_one_bounded_sql_chunk() -> None:
    runner, population, _, _, _ = await make_streaming_runner(
        minutes=4, chunk_minutes=240, population_size=3
    )
    dataset = runner.datasets["train-1"]

    await runner.run_population(population)

    assert dataset.telemetry.sql_queries == 1
    assert dataset.telemetry.shared_chunk_cache_hits == 2
    assert dataset.telemetry.shared_chunk_cache_entries == 1


async def test_dataset_mutation_during_run_is_persisted_and_disqualified() -> None:
    runner, population, experiments, _, _ = await make_streaming_runner(
        minutes=6, chunk_minutes=2
    )
    dataset = runner.datasets["train-1"]

    async def mutate_future(step) -> None:
        if step.step_number != 1:
            return
        symbol = runner.spec.symbols[0]
        values = await dataset._repository.get_range(  # noqa: SLF001
            symbol,
            dataset.config.timeframe,
            start_time=dataset.config.end_time - dataset.config.step,
            end_time=dataset.config.end_time,
            source=dataset.config.source,
        )
        candle = values[0]
        await dataset._repository.upsert(  # noqa: SLF001
            candle.model_copy(
                update={
                    "close": candle.close + Decimal("0.5"),
                    "high": candle.high + Decimal("0.5"),
                }
            )
        )

    runner._run_step_hook = mutate_future
    with pytest.raises(DatasetMutationError):
        await runner.run_population(population)
    runs = await experiments.list_runs(runner.spec.experiment_id)
    events = await experiments.list_integrity_events(runner.spec.experiment_id)
    assert runs[0].status is RunStatus.DISQUALIFIED
    assert any(
        event.event_type is IntegrityViolationType.DATASET_MUTATION
        for event in events
    )
