from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from pydantic import ValidationError

from monster.experiment.models import (
    AggregateReport,
    ExperimentCheckpoint,
    ExperimentRecord,
    ExperimentRunResult,
    ExperimentSpec,
    ExperimentStatus,
    IntegrityEvent,
    PopulationMember,
    RunProgress,
)
from monster.storage.models import (
    ExperimentIntegrityEventRow,
    ExperimentMetricRow,
    ExperimentRow,
    ExperimentRunRow,
    ExperimentRunProgressRow,
    PopulationMemberRow,
)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _record(row: ExperimentRow) -> ExperimentRecord:
    return ExperimentRecord(
        spec=ExperimentSpec.model_validate(row.spec_payload),
        status=ExperimentStatus(row.status),
        checkpoint=(
            ExperimentCheckpoint.model_validate(row.checkpoint_payload)
            if row.checkpoint_payload is not None
            else None
        ),
        aggregate_report=(
            AggregateReport.model_validate(row.aggregate_payload)
            if row.aggregate_payload is not None
            else None
        ),
        result_fingerprint=row.result_fingerprint,
        failure=row.failure,
        started_at=_utc(row.started_at) if row.started_at else None,
        completed_at=_utc(row.completed_at) if row.completed_at else None,
    )


class SQLAlchemyExperimentRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def create(self, spec: ExperimentSpec) -> ExperimentRecord:
        async with self._sessions() as session, session.begin():
            row = await session.get(ExperimentRow, spec.experiment_id)
            payload = spec.model_dump(mode="json")
            if row is not None:
                if row.spec_payload != payload:
                    raise ValueError("immutable experiment spec mismatch")
                return _record(row)
            row = ExperimentRow(
                experiment_id=spec.experiment_id,
                status=ExperimentStatus.CREATED.value,
                experiment_version=spec.experiment_version,
                name=spec.name,
                strategy_id=spec.strategy_id,
                strategy_version=spec.strategy_version,
                strategy_config_fingerprint=spec.strategy_config_fingerprint,
                dataset_fingerprint=spec.dataset_fingerprint,
                spec_payload=payload,
                resource_policy=spec.resource_policy.model_dump(mode="json"),
                checkpoint_payload=None,
                aggregate_payload=None,
                result_fingerprint=None,
                failure=None,
                created_at=spec.created_at,
                started_at=None,
                completed_at=None,
                updated_at=spec.created_at,
            )
            session.add(row)
            await session.flush()
            return _record(row)

    async def get(self, experiment_id: str) -> ExperimentRecord | None:
        async with self._sessions() as session:
            row = await session.get(ExperimentRow, experiment_id)
        return _record(row) if row is not None else None

    async def update(
        self,
        experiment_id: str,
        *,
        status: ExperimentStatus,
        checkpoint: ExperimentCheckpoint | None = None,
        aggregate_report: AggregateReport | None = None,
        result_fingerprint: str | None = None,
        failure: str | None = None,
        changed_at: datetime,
    ) -> ExperimentRecord:
        async with self._sessions() as session, session.begin():
            row = await session.scalar(
                select(ExperimentRow)
                .where(ExperimentRow.experiment_id == experiment_id)
                .with_for_update()
            )
            if row is None:
                raise ValueError("experiment not found")
            row.status = status.value
            if checkpoint is not None:
                row.checkpoint_payload = checkpoint.model_dump(mode="json")
            if aggregate_report is not None:
                row.aggregate_payload = aggregate_report.model_dump(mode="json")
            if result_fingerprint is not None:
                row.result_fingerprint = result_fingerprint
            row.failure = failure
            if row.started_at is None and status is ExperimentStatus.RUNNING:
                row.started_at = changed_at
            if status in {
                ExperimentStatus.COMPLETED,
                ExperimentStatus.FAILED,
                ExperimentStatus.DISQUALIFIED,
            }:
                row.completed_at = changed_at
            row.updated_at = changed_at
            await session.flush()
            return _record(row)

    async def save_run(self, result: ExperimentRunResult) -> None:
        now = datetime.now(UTC)
        async with self._sessions() as session, session.begin():
            row = await session.get(ExperimentRunRow, result.run_id)
            payload = result.model_dump(mode="json")
            if row is None:
                row = ExperimentRunRow(
                    run_id=result.run_id,
                    experiment_id=result.experiment_id,
                    monster_id=result.monster_id,
                    attempt=result.attempt,
                    period_id=result.period.period_id,
                    evaluation_role=result.period.evaluation_role.value,
                    start_time=result.period.start_time,
                    end_time=result.period.end_time,
                    dataset_fingerprint=result.period.dataset_fingerprint,
                    replay_session_id=result.replay_session_id,
                    status=result.status.value,
                    result_payload=payload,
                    gate_diagnostics=(
                        result.gate_diagnostics.model_dump(mode="json")
                        if result.gate_diagnostics
                        else None
                    ),
                    resource_observation=(
                        result.resource.model_dump(mode="json")
                        if result.resource
                        else None
                    ),
                    result_fingerprint=result.result_fingerprint,
                    failure=result.failure,
                    created_at=now,
                    updated_at=now,
                )
                session.add(row)
            else:
                existing = ExperimentRunResult.model_validate(row.result_payload)
                if existing.status.value in {"COMPLETED", "DISQUALIFIED"}:
                    if existing != result:
                        raise ValueError("immutable completed experiment run mismatch")
                    return
                row.attempt = result.attempt
                row.replay_session_id = result.replay_session_id
                row.status = result.status.value
                row.result_payload = payload
                row.gate_diagnostics = (
                    result.gate_diagnostics.model_dump(mode="json")
                    if result.gate_diagnostics
                    else None
                )
                row.resource_observation = (
                    result.resource.model_dump(mode="json") if result.resource else None
                )
                row.result_fingerprint = result.result_fingerprint
                row.failure = result.failure
                row.updated_at = now
            if result.metrics is not None:
                await session.flush()
                metric = await session.get(ExperimentMetricRow, result.run_id)
                if metric is None:
                    session.add(
                        ExperimentMetricRow(
                            run_id=result.run_id,
                            experiment_id=result.experiment_id,
                            metrics_payload=result.metrics.model_dump(mode="json"),
                            controls_payload=[
                                item.model_dump(mode="json") for item in result.controls
                            ],
                        )
                    )

    async def list_runs(self, experiment_id: str) -> list[ExperimentRunResult]:
        async with self._sessions() as session:
            rows = (
                await session.scalars(
                    select(ExperimentRunRow)
                    .where(ExperimentRunRow.experiment_id == experiment_id)
                    .order_by(
                        ExperimentRunRow.start_time,
                        ExperimentRunRow.monster_id,
                        ExperimentRunRow.run_id,
                    )
                )
            ).all()
        return [ExperimentRunResult.model_validate(row.result_payload) for row in rows]

    async def save_member(
        self, experiment_id: str, population_id: str, member: PopulationMember
    ) -> None:
        async with self._sessions() as session, session.begin():
            row = await session.get(
                PopulationMemberRow, (experiment_id, member.monster_id)
            )
            payload = member.model_dump(mode="json")
            if row is not None:
                if row.member_payload != payload or row.population_id != population_id:
                    raise ValueError("immutable population member mismatch")
                return
            session.add(
                PopulationMemberRow(
                    experiment_id=experiment_id,
                    monster_id=member.monster_id,
                    population_id=population_id,
                    strategy_id=member.strategy_id,
                    strategy_version=member.strategy_version,
                    config_fingerprint=member.config_fingerprint,
                    member_payload=payload,
                )
            )

    async def list_members(self, experiment_id: str) -> list[PopulationMember]:
        async with self._sessions() as session:
            rows = (
                await session.scalars(
                    select(PopulationMemberRow)
                    .where(PopulationMemberRow.experiment_id == experiment_id)
                    .order_by(PopulationMemberRow.monster_id)
                )
            ).all()
        return [PopulationMember.model_validate(row.member_payload) for row in rows]

    async def save_integrity_events(self, events: tuple[IntegrityEvent, ...]) -> None:
        async with self._sessions() as session, session.begin():
            for event in events:
                if await session.get(ExperimentIntegrityEventRow, event.event_id):
                    continue
                session.add(
                    ExperimentIntegrityEventRow(
                        event_id=event.event_id,
                        experiment_id=event.experiment_id,
                        run_id=event.run_id,
                        monster_id=event.monster_id,
                        event_type=event.event_type.value,
                        severity=event.severity.value,
                        detected_at=event.detected_at,
                        details=event.details,
                    )
                )

    async def list_integrity_events(
        self, experiment_id: str
    ) -> list[IntegrityEvent]:
        async with self._sessions() as session:
            rows = (
                await session.scalars(
                    select(ExperimentIntegrityEventRow)
                    .where(
                        ExperimentIntegrityEventRow.experiment_id == experiment_id
                    )
                    .order_by(
                        ExperimentIntegrityEventRow.detected_at,
                        ExperimentIntegrityEventRow.event_id,
                    )
                )
            ).all()
        return [
            IntegrityEvent(
                event_id=row.event_id,
                experiment_id=row.experiment_id,
                run_id=row.run_id,
                monster_id=row.monster_id,
                event_type=row.event_type,
                severity=row.severity,
                detected_at=_utc(row.detected_at),
                details=row.details,
            )
            for row in rows
        ]

    async def save_progress(self, progress: RunProgress) -> None:
        async with self._sessions() as session, session.begin():
            row = await session.get(ExperimentRunProgressRow, progress.run_id)
            payload = progress.model_dump(mode="json")
            checkpoint_fingerprint = (
                progress.latest_checkpoint.checkpoint_fingerprint
                if progress.latest_checkpoint is not None
                else None
            )
            if row is None:
                row = ExperimentRunProgressRow(
                    run_id=progress.run_id,
                    experiment_id=progress.experiment_id,
                    state=progress.state.value,
                    current_simulation_time=progress.current_simulation_time,
                    total_steps=progress.total_steps,
                    completed_steps=progress.completed_steps,
                    progress_payload=payload,
                    checkpoint_count=1 if checkpoint_fingerprint else 0,
                    started_at=progress.started_at,
                    updated_at=progress.updated_at,
                )
                session.add(row)
                return
            existing = RunProgress.model_validate(row.progress_payload)
            if progress.completed_steps < existing.completed_steps:
                raise ValueError("run progress cannot move backwards")
            existing_fingerprint = (
                existing.latest_checkpoint.checkpoint_fingerprint
                if existing.latest_checkpoint is not None
                else None
            )
            if checkpoint_fingerprint and checkpoint_fingerprint != existing_fingerprint:
                row.checkpoint_count += 1
            row.state = progress.state.value
            row.current_simulation_time = progress.current_simulation_time
            row.total_steps = progress.total_steps
            row.completed_steps = progress.completed_steps
            row.progress_payload = payload
            row.started_at = progress.started_at
            row.updated_at = progress.updated_at

    async def get_progress(self, run_id: str) -> RunProgress | None:
        async with self._sessions() as session:
            row = await session.get(ExperimentRunProgressRow, run_id)
        if row is None:
            return None
        return self._load_progress(row.progress_payload)

    async def list_progress(self, experiment_id: str) -> list[RunProgress]:
        async with self._sessions() as session:
            rows = (
                await session.scalars(
                    select(ExperimentRunProgressRow)
                    .where(ExperimentRunProgressRow.experiment_id == experiment_id)
                    .order_by(
                        ExperimentRunProgressRow.updated_at,
                        ExperimentRunProgressRow.run_id,
                    )
                )
            ).all()
        return [self._load_progress(row.progress_payload) for row in rows]

    @staticmethod
    def _load_progress(payload: dict) -> RunProgress:
        try:
            return RunProgress.model_validate(payload)
        except ValidationError:
            from monster.experiment.checkpoint import upgrade_legacy_checkpoint_payload

            return RunProgress.model_validate(
                upgrade_legacy_checkpoint_payload(payload)
            )
