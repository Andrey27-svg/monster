from __future__ import annotations

from datetime import datetime
from typing import Protocol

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
    RunStatus,
)


class ExperimentRepository(Protocol):
    async def create(self, spec: ExperimentSpec) -> ExperimentRecord: ...

    async def get(self, experiment_id: str) -> ExperimentRecord | None: ...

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
    ) -> ExperimentRecord: ...

    async def save_run(self, result: ExperimentRunResult) -> None: ...

    async def list_runs(self, experiment_id: str) -> list[ExperimentRunResult]: ...

    async def save_member(
        self, experiment_id: str, population_id: str, member: PopulationMember
    ) -> None: ...

    async def list_members(
        self, experiment_id: str
    ) -> list[PopulationMember]: ...

    async def save_integrity_events(self, events: tuple[IntegrityEvent, ...]) -> None: ...

    async def list_integrity_events(
        self, experiment_id: str
    ) -> list[IntegrityEvent]: ...

    async def save_progress(self, progress: RunProgress) -> None: ...

    async def get_progress(self, run_id: str) -> RunProgress | None: ...

    async def list_progress(self, experiment_id: str) -> list[RunProgress]: ...


class InMemoryExperimentRepository:
    def __init__(self) -> None:
        self.records: dict[str, ExperimentRecord] = {}
        self.runs: dict[str, ExperimentRunResult] = {}
        self.members: dict[tuple[str, str], PopulationMember] = {}
        self.integrity_events: dict[str, IntegrityEvent] = {}
        self.progress: dict[str, RunProgress] = {}

    async def create(self, spec: ExperimentSpec) -> ExperimentRecord:
        existing = self.records.get(spec.experiment_id)
        if existing is not None:
            if existing.spec != spec:
                raise ValueError("immutable experiment spec mismatch")
            return existing
        record = ExperimentRecord(spec=spec, status=ExperimentStatus.CREATED)
        self.records[spec.experiment_id] = record
        return record

    async def get(self, experiment_id: str) -> ExperimentRecord | None:
        return self.records.get(experiment_id)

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
        record = self.records[experiment_id]
        updated = record.model_copy(
            update={
                "status": status,
                "checkpoint": checkpoint or record.checkpoint,
                "aggregate_report": aggregate_report or record.aggregate_report,
                "result_fingerprint": result_fingerprint or record.result_fingerprint,
                "failure": failure,
                "started_at": record.started_at
                or (changed_at if status is ExperimentStatus.RUNNING else None),
                "completed_at": (
                    changed_at
                    if status
                    in {
                        ExperimentStatus.COMPLETED,
                        ExperimentStatus.FAILED,
                        ExperimentStatus.DISQUALIFIED,
                    }
                    else record.completed_at
                ),
            }
        )
        self.records[experiment_id] = updated
        return updated

    async def save_run(self, result: ExperimentRunResult) -> None:
        existing = self.runs.get(result.run_id)
        if (
            existing is not None
            and existing.status
            in {RunStatus.COMPLETED, RunStatus.DISQUALIFIED}
            and existing != result
        ):
            raise ValueError("immutable completed experiment run mismatch")
        self.runs[result.run_id] = result

    async def list_runs(self, experiment_id: str) -> list[ExperimentRunResult]:
        return sorted(
            (
                result
                for result in self.runs.values()
                if result.experiment_id == experiment_id
            ),
            key=lambda item: (item.period.start_time, item.monster_id, item.run_id),
        )

    async def save_member(
        self, experiment_id: str, population_id: str, member: PopulationMember
    ) -> None:
        del population_id
        key = (experiment_id, member.monster_id)
        existing = self.members.get(key)
        if existing is not None and existing != member:
            raise ValueError("immutable population member mismatch")
        self.members[key] = member

    async def list_members(self, experiment_id: str) -> list[PopulationMember]:
        return sorted(
            (
                member
                for (stored_experiment_id, _), member in self.members.items()
                if stored_experiment_id == experiment_id
            ),
            key=lambda item: item.monster_id,
        )

    async def save_integrity_events(self, events: tuple[IntegrityEvent, ...]) -> None:
        for event in events:
            self.integrity_events.setdefault(event.event_id, event)

    async def list_integrity_events(
        self, experiment_id: str
    ) -> list[IntegrityEvent]:
        return sorted(
            (
                event
                for event in self.integrity_events.values()
                if event.experiment_id == experiment_id
            ),
            key=lambda item: (item.detected_at, item.event_id),
        )

    async def save_progress(self, progress: RunProgress) -> None:
        existing = self.progress.get(progress.run_id)
        if existing is not None and progress.completed_steps < existing.completed_steps:
            raise ValueError("run progress cannot move backwards")
        self.progress[progress.run_id] = progress

    async def get_progress(self, run_id: str) -> RunProgress | None:
        return self.progress.get(run_id)

    async def list_progress(self, experiment_id: str) -> list[RunProgress]:
        return sorted(
            (
                item
                for item in self.progress.values()
                if item.experiment_id == experiment_id
            ),
            key=lambda item: (item.period_id, item.monster_id, item.run_id),
        )
