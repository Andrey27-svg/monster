from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from monster.decision.metrics import control_baselines
from monster.decision.audit import (
    DecisionAuditContext,
    content_fingerprint,
)
from monster.decision.policy import BaselineDecisionPolicy, DecisionPolicyConfig
from monster.decision.replay import DecisionReplayRunner
from monster.decision.repository import DecisionRepository
from monster.experiment.fingerprint import (
    deterministic_id,
    fingerprint,
    fingerprint_async_sequence,
)
from monster.experiment.integrity import IntegrityAuditor
from monster.experiment.metrics import aggregate_runs
from monster.experiment.models import (
    ExperimentCheckpoint,
    ExperimentPeriod,
    ExperimentRunResult,
    ExperimentSpec,
    ExperimentStatus,
    IntegrityDisposition,
    IntegrityResult,
    PopulationMember,
    PopulationResult,
    PopulationSpec,
    RunCheckpoint,
    RunProgress,
    RunProgressState,
    RunStatus,
    IntegritySeverity,
    IntegrityViolationType,
    make_run_checkpoint,
)
from monster.experiment.repository import ExperimentRepository
from monster.experiment.resource import (
    ESTIMATED_COLD_ARCHIVE_ROW_BYTES,
    ESTIMATED_COMPACT_AUDIT_ROW_BYTES,
    ResourceGovernor,
    ResourceLimitExceeded,
)
from monster.experiment.shared import SharedReplayDatasetSource
from monster.experiment.streaming import (
    GateAccumulatorState,
    StreamingGateAccumulator,
    StreamingMetricsAccumulator,
    StreamingMetricsState,
)
from monster.features.calculator import FeatureCalculator
from monster.paper.repository import PaperRepository
from monster.replay.models import PlaybackMode, ReplayConfig, ReplayStep
from monster.replay.cache import ReplaySnapshotCache
from monster.replay.session import ReplaySession, ReplaySessionStore
from monster.replay.source import ReplayMarketDataset
from monster.replay.streaming import DatasetMutationError
from monster.risk.policy import RiskPolicy
from monster.risk.service import RiskRepository
from monster.scanner.service import ScannerService


PaperRepositoryFactory = Callable[[str], PaperRepository]
ESTIMATED_COMPACT_DECISION_AUDIT_BYTES = ESTIMATED_COMPACT_AUDIT_ROW_BYTES
ESTIMATED_COLD_ARCHIVE_BYTES_PER_DECISION = ESTIMATED_COLD_ARCHIVE_ROW_BYTES


class ExperimentPaused(RuntimeError):
    pass


class CheckpointIntegrityError(ValueError):
    """A persisted mid-run checkpoint cannot be trusted for deterministic resume."""


class ExperimentRunner:
    def __init__(
        self,
        *,
        spec: ExperimentSpec,
        datasets: dict[str, ReplayMarketDataset],
        scanner: ScannerService,
        risk_policy: RiskPolicy,
        experiments: ExperimentRepository,
        decisions: DecisionRepository,
        risk_repository: RiskRepository,
        paper_repository_factory: PaperRepositoryFactory,
        replay_store: ReplaySessionStore,
        calculator: FeatureCalculator | None = None,
        requested_open_notional_rub: Decimal = Decimal("100"),
        governor: ResourceGovernor | None = None,
        wall_time_provider: Callable[[], datetime] | None = None,
        snapshot_cache: ReplaySnapshotCache | None = None,
        shared_snapshots: bool = True,
        run_step_hook: Callable[[ReplayStep], Awaitable[None]] | None = None,
    ) -> None:
        self.spec = spec
        self.datasets = datasets
        self.scanner = scanner
        self.risk_policy = risk_policy
        self.experiments = experiments
        self.decisions = decisions
        self.risk_repository = risk_repository
        self.paper_repository_factory = paper_repository_factory
        self.replay_store = replay_store
        self.calculator = calculator or FeatureCalculator()
        self.requested_open_notional_rub = requested_open_notional_rub
        self.governor = governor or ResourceGovernor(spec.resource_policy)
        self._now = wall_time_provider or (lambda: datetime.now(UTC))
        self.snapshot_cache = snapshot_cache or ReplaySnapshotCache(
            max_entries=spec.resource_policy.cache_max_entries,
            enabled=shared_snapshots,
        )
        self._run_step_hook = run_step_hook
        self._validate_datasets()

    async def run_single(self) -> PopulationResult:
        member = PopulationMember(
            monster_id="baseline-v1",
            strategy_id=self.spec.strategy_id,
            strategy_version=self.spec.strategy_version,
            strategy_config=self.spec.strategy_config,
            config_fingerprint=self.spec.strategy_config_fingerprint,
        )
        population = PopulationSpec(
            population_id=deterministic_id(
                "population",
                {"experiment_id": self.spec.experiment_id, "members": (member,)},
            ),
            members=(member,),
            experiment=self.spec,
        )
        return await self.run_population(population)

    async def run_population(self, population: PopulationSpec) -> PopulationResult:
        if population.experiment != self.spec:
            raise ValueError("population experiment does not match runner")
        if len(population.members) == 1:
            # A single member can never hit the cross-member immutable snapshot cache.
            # Retaining thousands of Pydantic ReplaySteps only raises long-run RSS.
            self.snapshot_cache.enabled = False
            self.snapshot_cache.clear()
        record = await self.experiments.create(self.spec)
        for member in population.members:
            await self.experiments.save_member(
                self.spec.experiment_id, population.population_id, member
            )
        existing_runs = await self.experiments.list_runs(self.spec.experiment_id)
        if record.status in {
            ExperimentStatus.COMPLETED,
            ExperimentStatus.DISQUALIFIED,
        }:
            return self._population_result(population, tuple(existing_runs))
        await self.experiments.update(
            self.spec.experiment_id,
            status=ExperimentStatus.RUNNING,
            checkpoint=record.checkpoint,
            changed_at=self._now(),
        )

        completed = {
            item.run_id: item
            for item in existing_runs
            if item.status in {RunStatus.COMPLETED, RunStatus.DISQUALIFIED}
        }
        work = [
            (member, period)
            for member in population.members
            for period in self.spec.periods
            if self._run_id(member, period) not in completed
        ]
        all_results = list(completed.values())
        next_index = len(completed)
        try:
            estimated_remaining_decisions = sum(
                int((period.end_time - period.start_time).total_seconds() / 60)
                * len(self.spec.symbols)
                for _member, period in work
            )
            self.governor.ensure_estimated_audit_storage(
                hot_bytes=(
                    estimated_remaining_decisions
                    * ESTIMATED_COMPACT_DECISION_AUDIT_BYTES
                ),
                cold_archive_bytes=(
                    estimated_remaining_decisions
                    * ESTIMATED_COLD_ARCHIVE_BYTES_PER_DECISION
                ),
                write_buffer_bytes=(
                    self.spec.resource_policy.audit_write_buffer_rows
                    * ESTIMATED_COMPACT_DECISION_AUDIT_BYTES
                ),
            )
            for batch in self.governor.batches(work):
                self.governor.ensure_within_limits()
                batch_results = await self.governor.run_batch(batch, self._execute_item)
                all_results.extend(batch_results)
                next_index += len(batch_results)
                checkpoint = ExperimentCheckpoint(
                    completed_run_ids=tuple(
                        sorted(
                            item.run_id
                            for item in all_results
                            if item.status
                            in {RunStatus.COMPLETED, RunStatus.DISQUALIFIED}
                        )
                    ),
                    next_work_item_index=next_index,
                    updated_at=self._now(),
                    resource=self.governor.observe(),
                )
                await self.experiments.update(
                    self.spec.experiment_id,
                    status=ExperimentStatus.RUNNING,
                    checkpoint=checkpoint,
                    changed_at=self._now(),
                )
        except ResourceLimitExceeded as exc:
            checkpoint = ExperimentCheckpoint(
                completed_run_ids=tuple(sorted(item.run_id for item in all_results)),
                next_work_item_index=next_index,
                updated_at=self._now(),
                resource=exc.observation,
            )
            await self.experiments.update(
                self.spec.experiment_id,
                status=ExperimentStatus.PAUSED,
                checkpoint=checkpoint,
                failure=exc.observation.pause_reason,
                changed_at=self._now(),
            )
            raise ExperimentPaused(exc.observation.pause_reason) from exc

        result = self._population_result(population, tuple(all_results))
        status = (
            ExperimentStatus.DISQUALIFIED
            if any(
                item.integrity.disposition is IntegrityDisposition.DISQUALIFIED
                for item in all_results
            )
            else ExperimentStatus.COMPLETED
        )
        single_aggregate = (
            result.aggregate_reports[population.members[0].monster_id]
            if len(population.members) == 1
            else None
        )
        await self.experiments.update(
            self.spec.experiment_id,
            status=status,
            aggregate_report=single_aggregate,
            result_fingerprint=result.result_fingerprint,
            changed_at=self._now(),
        )
        return result

    async def _execute_item(
        self, item: tuple[PopulationMember, ExperimentPeriod]
    ) -> ExperimentRunResult:
        member, period = item
        run_id = self._run_id(member, period)
        prior = next(
            (
                value
                for value in await self.experiments.list_runs(self.spec.experiment_id)
                if value.run_id == run_id
            ),
            None,
        )
        attempt = (prior.attempt + 1) if prior else 1
        auditor = IntegrityAuditor(self.spec, monster_id=member.monster_id, run_id=run_id)
        auditor.record_partition_access(
            requested_role=period.evaluation_role,
            granted_role=period.evaluation_role,
        )
        auditor.verify_config(
            strategy_config=member.strategy_config,
            expected_strategy_fingerprint=member.config_fingerprint,
            # Compare the policy that will actually authorize execution, not a
            # second copy of the persisted spec payload.
            risk_config=self.risk_policy.config.model_dump(mode="json"),
        )
        pending = ExperimentRunResult(
            run_id=run_id,
            attempt=attempt,
            experiment_id=self.spec.experiment_id,
            monster_id=member.monster_id,
            replay_session_id=None,
            period=period,
            status=RunStatus.RUNNING,
            integrity=auditor.result(),
        )
        await self.experiments.save_run(pending)
        preflight_integrity = auditor.result()
        if preflight_integrity.disposition is IntegrityDisposition.DISQUALIFIED:
            await self.experiments.save_integrity_events(preflight_integrity.events)
            disqualified = pending.model_copy(
                update={
                    "status": RunStatus.DISQUALIFIED,
                    "integrity": preflight_integrity,
                    "resource": self.governor.observe(),
                    "result_fingerprint": fingerprint(
                        {
                            "run_id": run_id,
                            "period": period,
                            "integrity": {
                                "disposition": preflight_integrity.disposition,
                                "events": [
                                    {
                                        "type": event.event_type,
                                        "severity": event.severity,
                                        "details": event.details,
                                    }
                                    for event in preflight_integrity.events
                                ],
                            },
                        }
                    ),
                }
            )
            await self.experiments.save_run(disqualified)
            return disqualified
        replay_session_id = deterministic_id("experiment-replay", {"run_id": run_id})
        running = pending.model_copy(update={"replay_session_id": replay_session_id})
        await self.experiments.save_run(running)
        replay: ReplaySession | None = None
        decision_runner: DecisionReplayRunner | None = None
        metrics_accumulator: StreamingMetricsAccumulator | None = None
        gate_accumulator: StreamingGateAccumulator | None = None
        latest_checkpoint: RunCheckpoint | None = None
        started_at = self._now()
        try:
            dataset = self.datasets[period.period_id]
            estimated_decisions = int(
                (period.end_time - period.start_time).total_seconds() / 60
            ) * len(self.spec.symbols)
            self.governor.ensure_estimated_audit_storage(
                hot_bytes=(
                    estimated_decisions * ESTIMATED_COMPACT_DECISION_AUDIT_BYTES
                ),
                cold_archive_bytes=(
                    estimated_decisions
                    * ESTIMATED_COLD_ARCHIVE_BYTES_PER_DECISION
                ),
                write_buffer_bytes=(
                    self.spec.resource_policy.audit_write_buffer_rows
                    * ESTIMATED_COMPACT_DECISION_AUDIT_BYTES
                ),
            )
            policy_config = DecisionPolicyConfig.model_validate(member.strategy_config)
            try:
                prior_progress = await self.experiments.get_progress(run_id)
            except ValueError as exc:
                raise CheckpointIntegrityError(
                    "persisted checkpoint payload failed validation"
                ) from exc
            if prior_progress is not None:
                started_at = prior_progress.started_at or started_at
                latest_checkpoint = prior_progress.latest_checkpoint
            if latest_checkpoint is not None:
                self._validate_checkpoint(
                    latest_checkpoint,
                    run_id=run_id,
                    replay_session_id=replay_session_id,
                    period=period,
                    member=member,
                    dataset=dataset,
                )
                metrics_accumulator = StreamingMetricsAccumulator(
                    StreamingMetricsState.model_validate(
                        latest_checkpoint.metrics_state
                    )
                )
                gate_accumulator = StreamingGateAccumulator(
                    policy_config,
                    GateAccumulatorState.model_validate(latest_checkpoint.gate_state),
                )
                resume_state = await self.replay_store.get(replay_session_id)
                if resume_state is None:
                    raise ValueError("checkpoint replay state is missing")
                if (
                    resume_state.current_time
                    != latest_checkpoint.current_simulation_time
                    or resume_state.steps_completed != latest_checkpoint.completed_steps
                ):
                    raise ValueError("checkpoint and replay state diverged")
            else:
                metrics_accumulator = StreamingMetricsAccumulator.create(
                    self.spec.starting_capital_rub
                )
                gate_accumulator = StreamingGateAccumulator(policy_config)
                resume_state = None
            replay = await ReplaySession.create(
                config=self._replay_config(period),
                source=SharedReplayDatasetSource(dataset),
                calculator=self.calculator,
                scanner=self.scanner,
                replay_session_id=replay_session_id,
                repository=self.paper_repository_factory(replay_session_id),
                store=self.replay_store,
                wall_time_provider=self._now,
                retain_equity_curve=False,
                equity_observer=metrics_accumulator.observe_equity,
                snapshot_cache=self.snapshot_cache,
                resume_state=resume_state,
                initial_exposure_time=timedelta(
                    seconds=float(metrics_accumulator.state.exposure_seconds)
                ),
            )
            if (
                latest_checkpoint is not None
                and latest_checkpoint.source_cursor is not None
                and replay.dataset.cursor != latest_checkpoint.source_cursor
            ):
                raise CheckpointIntegrityError("checkpoint source cursor mismatch")
            await self.decisions.register_audit_context(
                DecisionAuditContext(
                    account_id=replay_session_id,
                    experiment_id=self.spec.experiment_id,
                    run_id=run_id,
                    member_id=member.monster_id,
                    strategy_config_fingerprint=member.config_fingerprint,
                    dataset_fingerprint=period.dataset_fingerprint,
                    dataset_manifest_fingerprint=(
                        dataset.manifest.manifest_fingerprint
                    ),
                    policy_payload_fingerprint=content_fingerprint(
                        "POLICY", policy_config.model_dump(mode="json")
                    ),
                    created_at=period.start_time,
                ),
                policy_config.model_dump(mode="json"),
            )
            decision_runner = await DecisionReplayRunner.create(
                replay,
                decision_policy=BaselineDecisionPolicy(policy_config),
                risk_policy=self.risk_policy,
                decision_repository=self.decisions,
                risk_repository=self.risk_repository,
                requested_open_notional_rub=self.requested_open_notional_rub,
            )
            if latest_checkpoint is not None:
                actual_account_fingerprint = await self._account_state_fingerprint(
                    replay, decision_runner
                )
                if actual_account_fingerprint != latest_checkpoint.account_state_fingerprint:
                    auditor.record(
                        IntegrityViolationType.CHECKPOINT_TAMPERING,
                        IntegritySeverity.CRITICAL,
                        {"reason": "account_state_fingerprint_mismatch"},
                    )
                    integrity = auditor.result()
                    await self.experiments.save_integrity_events(integrity.events)
                    disqualified = running.model_copy(
                        update={
                            "status": RunStatus.DISQUALIFIED,
                            "integrity": integrity,
                            "resource": self.governor.observe(),
                            "failure": "checkpoint account state mismatch",
                            "result_fingerprint": fingerprint(
                                {
                                    "run_id": run_id,
                                    "period": period,
                                    "integrity": integrity.disposition,
                                }
                            ),
                        }
                    )
                    await self.experiments.save_run(disqualified)
                    return disqualified

            latest_checkpoint = await self._save_run_progress(
                run_id=run_id,
                member=member,
                period=period,
                replay=replay,
                decision_runner=decision_runner,
                metrics=metrics_accumulator,
                gates=gate_accumulator,
                state=RunProgressState.RUNNING,
                started_at=started_at,
                latest_checkpoint=latest_checkpoint,
                create_checkpoint=latest_checkpoint is None,
            )

            async def streaming_step(
                step: ReplayStep, outcomes
            ) -> None:
                nonlocal latest_checkpoint
                for outcome in outcomes:
                    if outcome.audit_record is None:
                        raise ValueError("streaming decision outcome has no audit record")
                    metrics_accumulator.observe_record(
                        outcome.audit_record, outcome.fill
                    )
                    gate_accumulator.observe(outcome.audit_record)
                metrics_accumulator.set_exposure(replay.exposure_time)
                if self._run_step_hook is not None:
                    await self._run_step_hook(step)
                # Hard limits and explicit pause requests must be observed at a
                # step boundary so the just-completed state can be checkpointed.
                self.governor.ensure_within_limits()
                checkpoint_due = (
                    step.step_number
                    % self.spec.resource_policy.checkpoint_interval_steps
                    == 0
                    or replay.engine.clock.finished
                )
                progress_due = (
                    step.step_number
                    % self.spec.resource_policy.progress_interval_steps
                    == 0
                )
                if checkpoint_due or progress_due:
                    latest_checkpoint = await self._save_run_progress(
                        run_id=run_id,
                        member=member,
                        period=period,
                        replay=replay,
                        decision_runner=decision_runner,
                        metrics=metrics_accumulator,
                        gates=gate_accumulator,
                        state=RunProgressState.RUNNING,
                        started_at=started_at,
                        latest_checkpoint=latest_checkpoint,
                        create_checkpoint=checkpoint_due,
                    )
                if step.step_number % 60 == 0:
                    await self.governor.adaptive_pause_if_needed()

            await decision_runner.run_streaming(step_hook=streaming_step)
            verify_unchanged = getattr(dataset, "verify_unchanged", None)
            if verify_unchanged is not None:
                await verify_unchanged()
            if metrics_accumulator.state.execution_risk_mismatches:
                auditor.record(
                    IntegrityViolationType.EXECUTION_RISK_MISMATCH,
                    IntegritySeverity.CRITICAL,
                    {
                        "count": metrics_accumulator.state.execution_risk_mismatches
                    },
                )
            integrity = auditor.result()
            await self.experiments.save_integrity_events(integrity.events)
            account = await replay.account()
            metrics = metrics_accumulator.result(
                ending_equity=account.equity,
                evaluation_duration=period.end_time - period.start_time,
                step=replay.config.step,
            )
            gates = gate_accumulator.result()
            controls = control_baselines(config=replay.config, dataset=dataset)
            decision_sequence = await fingerprint_async_sequence(
                self.decisions.iter_decisions(replay_session_id),
                transform=lambda record: {
                    "decision_id": record.decision.decision_id,
                    "action": record.decision.action.value,
                    "reasons": record.decision.reason_codes,
                },
            )
            semantic_result = {
                "run_id": run_id,
                "monster_config": member.config_fingerprint,
                "period": period,
                "metrics": metrics,
                "controls": controls,
                "gate_diagnostics": gates,
                "integrity": {
                    "disposition": integrity.disposition,
                    "events": [
                        {
                            "type": event.event_type,
                            "severity": event.severity,
                            "details": event.details,
                        }
                        for event in integrity.events
                    ],
                },
                "decision_sequence": decision_sequence,
            }
            result = ExperimentRunResult(
                run_id=run_id,
                attempt=attempt,
                experiment_id=self.spec.experiment_id,
                monster_id=member.monster_id,
                replay_session_id=replay_session_id,
                period=period,
                status=(
                    RunStatus.DISQUALIFIED
                    if integrity.disposition is IntegrityDisposition.DISQUALIFIED
                    else RunStatus.COMPLETED
                ),
                metrics=metrics,
                controls=controls,
                gate_diagnostics=gates,
                integrity=integrity,
                resource=self.governor.observe(),
                decision_sequence_fingerprint=decision_sequence,
                result_fingerprint=fingerprint(semantic_result),
            )
            await self.experiments.save_run(result)
            await self._save_run_progress(
                run_id=run_id,
                member=member,
                period=period,
                replay=replay,
                decision_runner=decision_runner,
                metrics=metrics_accumulator,
                gates=gate_accumulator,
                state=RunProgressState.COMPLETED,
                started_at=started_at,
                latest_checkpoint=latest_checkpoint,
                create_checkpoint=True,
            )
            return result
        except CheckpointIntegrityError as exc:
            auditor.record(
                IntegrityViolationType.CHECKPOINT_TAMPERING,
                IntegritySeverity.CRITICAL,
                {"reason": str(exc)},
            )
            integrity = auditor.result()
            await self.experiments.save_integrity_events(integrity.events)
            try:
                failed_progress = await self.experiments.get_progress(run_id)
            except ValueError:
                failed_progress = None
            if failed_progress is not None:
                await self.experiments.save_progress(
                    failed_progress.model_copy(
                        update={
                            "state": RunProgressState.FAILED,
                            "updated_at": self._now(),
                            "last_error": str(exc),
                        }
                    )
                )
            disqualified = running.model_copy(
                update={
                    "status": RunStatus.DISQUALIFIED,
                    "integrity": integrity,
                    "failure": str(exc),
                    "resource": self.governor.observe(),
                    "result_fingerprint": fingerprint(
                        {
                            "run_id": run_id,
                            "period": period,
                            "integrity": {
                                "disposition": integrity.disposition,
                                "events": [
                                    {
                                        "type": event.event_type,
                                        "severity": event.severity,
                                        "details": event.details,
                                    }
                                    for event in integrity.events
                                ],
                            },
                        }
                    ),
                }
            )
            await self.experiments.save_run(disqualified)
            return disqualified
        except ResourceLimitExceeded as exc:
            if (
                replay is not None
                and decision_runner is not None
                and metrics_accumulator is not None
                and gate_accumulator is not None
            ):
                latest_checkpoint = await self._save_run_progress(
                    run_id=run_id,
                    member=member,
                    period=period,
                    replay=replay,
                    decision_runner=decision_runner,
                    metrics=metrics_accumulator,
                    gates=gate_accumulator,
                    state=RunProgressState.PAUSED,
                    started_at=started_at,
                    latest_checkpoint=latest_checkpoint,
                    create_checkpoint=True,
                    last_error=exc.observation.pause_reason,
                )
            paused = running.model_copy(
                update={
                    "status": RunStatus.PAUSED,
                    "resource": exc.observation,
                }
            )
            await self.experiments.save_run(paused)
            raise
        except Exception as exc:
            dataset_mutation = isinstance(exc, DatasetMutationError)
            if dataset_mutation:
                auditor.record(
                    IntegrityViolationType.DATASET_MUTATION,
                    IntegritySeverity.CRITICAL,
                    {"reason": str(exc)},
                )
                await self.experiments.save_integrity_events(auditor.result().events)
            if (
                replay is not None
                and decision_runner is not None
                and metrics_accumulator is not None
                and gate_accumulator is not None
            ):
                await self._save_run_progress(
                    run_id=run_id,
                    member=member,
                    period=period,
                    replay=replay,
                    decision_runner=decision_runner,
                    metrics=metrics_accumulator,
                    gates=gate_accumulator,
                    state=RunProgressState.FAILED,
                    started_at=started_at,
                    latest_checkpoint=latest_checkpoint,
                    create_checkpoint=False,
                    last_error=f"{type(exc).__name__}: {exc}"[:500],
                )
            failed = running.model_copy(
                update={
                    "status": (
                        RunStatus.DISQUALIFIED if dataset_mutation else RunStatus.FAILED
                    ),
                    "integrity": auditor.result() if dataset_mutation else running.integrity,
                    "failure": f"{type(exc).__name__}: {exc}"[:500],
                    "resource": self.governor.observe(),
                }
            )
            await self.experiments.save_run(failed)
            raise

    async def _save_run_progress(
        self,
        *,
        run_id: str,
        member: PopulationMember,
        period: ExperimentPeriod,
        replay: ReplaySession,
        decision_runner: DecisionReplayRunner,
        metrics: StreamingMetricsAccumulator,
        gates: StreamingGateAccumulator,
        state: RunProgressState,
        started_at: datetime,
        latest_checkpoint: RunCheckpoint | None,
        create_checkpoint: bool,
        last_error: str | None = None,
    ) -> RunCheckpoint | None:
        total_steps = int(
            (period.end_time - period.start_time) / replay.config.step
        )
        completed_steps = replay.engine.clock.steps
        if create_checkpoint:
            # Replay state and the analytical accumulators are persisted at the
            # same simulation boundary. If a process dies between these writes,
            # the account fingerprint check fails closed on resume.
            await replay.persist()
            latest_checkpoint = make_run_checkpoint(
                run_id=run_id,
                replay_session_id=replay.replay_session_id,
                dataset_fingerprint=period.dataset_fingerprint,
                dataset_manifest_fingerprint=(
                    replay.dataset.manifest.manifest_fingerprint
                ),
                source_cursor=replay.dataset.cursor,
                strategy_config_fingerprint=member.config_fingerprint,
                risk_config_fingerprint=self.spec.risk_config_fingerprint,
                current_simulation_time=replay.current_time,
                total_steps=total_steps,
                completed_steps=completed_steps,
                metrics_state=metrics.state.model_dump(mode="json"),
                gate_state=gates.state.model_dump(mode="json"),
                account_state_fingerprint=await self._account_state_fingerprint(
                    replay, decision_runner
                ),
                created_at=self._now(),
            )
        existing_progress = await self.experiments.get_progress(run_id)
        if (
            existing_progress is not None
            and completed_steps < existing_progress.completed_steps
        ):
            # A crash can occur after a lightweight progress write but before the
            # next complete financial checkpoint. Resume must replay from the
            # checkpoint without making the externally visible high-water mark
            # move backwards. Once replay catches up, normal writes resume.
            await self.experiments.save_progress(
                existing_progress.model_copy(
                    update={
                        "state": state,
                        "updated_at": self._now(),
                        "resource": self.governor.observe(),
                        "last_error": last_error,
                    }
                )
            )
            return latest_checkpoint
        remaining = max(0, total_steps - completed_steps)
        progress_pct = (
            Decimal("100")
            if total_steps == 0
            else Decimal(completed_steps) * Decimal("100") / Decimal(total_steps)
        )
        progress = RunProgress(
            run_id=run_id,
            experiment_id=self.spec.experiment_id,
            monster_id=member.monster_id,
            period_id=period.period_id,
            state=state,
            started_at=started_at,
            updated_at=self._now(),
            current_simulation_time=replay.current_time,
            total_steps=total_steps,
            completed_steps=completed_steps,
            progress_pct=progress_pct,
            current_symbol=(self.spec.symbols[0] if len(self.spec.symbols) == 1 else None),
            latest_checkpoint=latest_checkpoint,
            resource=self.governor.observe(),
            last_error=last_error,
            estimated_remaining_steps=remaining,
            # A replay can be CPU, database, or cache bound. A synthetic ETA
            # would be misleading until enough stable wall-time samples exist.
            eta_seconds=None,
        )
        await self.experiments.save_progress(progress)
        return latest_checkpoint

    async def _account_state_fingerprint(
        self,
        replay: ReplaySession,
        decision_runner: DecisionReplayRunner,
    ) -> str:
        return fingerprint(
            {
                "account": await replay.account(),
                "positions": await replay.positions(),
                "risk": await decision_runner.execution.risk.status(),
            }
        )

    def _validate_checkpoint(
        self,
        checkpoint: RunCheckpoint,
        *,
        run_id: str,
        replay_session_id: str,
        period: ExperimentPeriod,
        member: PopulationMember,
        dataset: ReplayMarketDataset,
    ) -> None:
        if fingerprint(checkpoint.identity_payload()) != checkpoint.checkpoint_fingerprint:
            raise CheckpointIntegrityError("checkpoint fingerprint mismatch")
        expected_total_steps = int(
            (period.end_time - period.start_time) / self._replay_config(period).step
        )
        mismatches = {
            "run_id": checkpoint.run_id != run_id,
            "replay_session_id": checkpoint.replay_session_id != replay_session_id,
            "dataset_fingerprint": (
                checkpoint.dataset_fingerprint != period.dataset_fingerprint
            ),
            "dataset_manifest_fingerprint": (
                checkpoint.dataset_manifest_fingerprint is not None
                and checkpoint.dataset_manifest_fingerprint
                != dataset.manifest.manifest_fingerprint
            ),
            "source_cursor_time": (
                checkpoint.source_cursor is not None
                and checkpoint.source_cursor.prepared_as_of
                != checkpoint.current_simulation_time
            ),
            "strategy_config_fingerprint": (
                checkpoint.strategy_config_fingerprint != member.config_fingerprint
            ),
            "risk_config_fingerprint": (
                checkpoint.risk_config_fingerprint
                != self.spec.risk_config_fingerprint
            ),
            "total_steps": checkpoint.total_steps != expected_total_steps,
            "time_before_period": (
                checkpoint.current_simulation_time < period.start_time
            ),
            "time_after_period": (
                checkpoint.current_simulation_time > period.end_time
            ),
        }
        failed = sorted(name for name, mismatch in mismatches.items() if mismatch)
        if failed:
            raise CheckpointIntegrityError(
                f"checkpoint identity mismatch: {', '.join(failed)}"
            )

    def _population_result(
        self, population: PopulationSpec, runs: tuple[ExperimentRunResult, ...]
    ) -> PopulationResult:
        member_results = {
            member.monster_id: tuple(
                sorted(
                    (item for item in runs if item.monster_id == member.monster_id),
                    key=lambda value: value.period.start_time,
                )
            )
            for member in population.members
        }
        reports = {
            monster_id: aggregate_runs(results)
            for monster_id, results in member_results.items()
        }
        result_fingerprint = fingerprint(
            {
                "population_id": population.population_id,
                "member_results": {
                    key: [item.result_fingerprint for item in value]
                    for key, value in member_results.items()
                },
                # Runs contain wall-clock/resource observations. They are retained in
                # the report, but cannot participate in a semantic reproducibility ID.
                "aggregate_reports": {
                    key: report.model_dump(mode="json", exclude={"runs"})
                    for key, report in reports.items()
                },
            }
        )
        return PopulationResult(
            population_id=population.population_id,
            member_results=member_results,
            aggregate_reports=reports,
            result_fingerprint=result_fingerprint,
        )

    def _run_id(self, member: PopulationMember, period: ExperimentPeriod) -> str:
        return deterministic_id(
            "experiment-run",
            {
                "experiment_id": self.spec.experiment_id,
                "monster_id": member.monster_id,
                "config_fingerprint": member.config_fingerprint,
                "period": period,
            },
        )

    def _replay_config(self, period: ExperimentPeriod) -> ReplayConfig:
        return ReplayConfig(
            start_time=period.start_time,
            end_time=period.end_time,
            symbols=self.spec.symbols,
            playback_mode=PlaybackMode.FAST,
            warmup_candles=self.spec.warmup_candles,
            starting_balance_rub=self.spec.starting_capital_rub,
            rub_per_usdt=self.spec.rub_per_usdt,
            seed=self.spec.seed,
            execution=self.spec.execution,
        )

    def _validate_datasets(self) -> None:
        if set(self.datasets) != {period.period_id for period in self.spec.periods}:
            raise ValueError("one bounded dataset is required for every experiment period")
        for period in self.spec.periods:
            dataset = self.datasets[period.period_id]
            if dataset.fingerprint != period.dataset_fingerprint:
                raise ValueError("dataset fingerprint differs from immutable experiment spec")
            if not dataset.integrity.valid:
                raise ValueError("experiment dataset integrity failed")
