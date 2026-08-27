from __future__ import annotations

import asyncio
from typing import Protocol

from monster.forward.models import (
    ForwardAuditEvent,
    ForwardAutopsyLink,
    ForwardExperiment,
    ForwardMilestone,
    ForwardTradeEnrollment,
    ForwardTradeResult,
)


class ForwardRepository(Protocol):
    async def save_experiment(self, value: ForwardExperiment) -> bool: ...
    async def latest_experiment(self, experiment_id: str) -> ForwardExperiment | None: ...
    async def list_experiments(self) -> list[ForwardExperiment]: ...
    async def save_enrollment(self, value: ForwardTradeEnrollment) -> bool: ...
    async def get_enrollment(self, enrollment_id: str) -> ForwardTradeEnrollment | None: ...
    async def list_enrollments(self, experiment_id: str) -> list[ForwardTradeEnrollment]: ...
    async def save_result(self, value: ForwardTradeResult) -> bool: ...
    async def get_result(self, enrollment_id: str) -> ForwardTradeResult | None: ...
    async def list_results(self, experiment_id: str) -> list[ForwardTradeResult]: ...
    async def save_autopsy_link(self, value: ForwardAutopsyLink) -> bool: ...
    async def list_autopsy_links(self, experiment_id: str) -> list[ForwardAutopsyLink]: ...
    async def save_milestone(self, value: ForwardMilestone) -> bool: ...
    async def list_milestones(self, experiment_id: str) -> list[ForwardMilestone]: ...
    async def append_audit(self, value: ForwardAuditEvent) -> bool: ...
    async def list_audit(self, experiment_id: str) -> list[ForwardAuditEvent]: ...


class InMemoryForwardRepository:
    def __init__(self) -> None:
        self.experiments: dict[str, ForwardExperiment] = {}
        self.enrollments: dict[str, ForwardTradeEnrollment] = {}
        self.results: dict[str, ForwardTradeResult] = {}
        self.autopsy_links: dict[str, ForwardAutopsyLink] = {}
        self.milestones: dict[str, ForwardMilestone] = {}
        self.audit: dict[str, ForwardAuditEvent] = {}
        self._lock = asyncio.Lock()

    @staticmethod
    def _put(values: dict, key: str, value) -> bool:
        existing = values.get(key)
        if existing is not None:
            if existing != value:
                raise ValueError("immutable forward identity conflict")
            return False
        values[key] = value
        return True

    async def save_experiment(self, value: ForwardExperiment) -> bool:
        async with self._lock:
            return self._put(self.experiments, value.experiment_revision_id, value)

    async def latest_experiment(self, experiment_id: str) -> ForwardExperiment | None:
        values = [item for item in self.experiments.values() if item.experiment_id == experiment_id]
        return max(values, key=lambda item: (item.revision, item.experiment_revision_id), default=None)

    async def list_experiments(self) -> list[ForwardExperiment]:
        latest: dict[str, ForwardExperiment] = {}
        for item in self.experiments.values():
            current = latest.get(item.experiment_id)
            if current is None or item.revision > current.revision:
                latest[item.experiment_id] = item
        return sorted(latest.values(), key=lambda item: (item.created_at, item.experiment_id))

    async def save_enrollment(self, value: ForwardTradeEnrollment) -> bool:
        async with self._lock:
            return self._put(self.enrollments, value.enrollment_id, value)

    async def get_enrollment(self, enrollment_id: str) -> ForwardTradeEnrollment | None:
        return self.enrollments.get(enrollment_id)

    async def list_enrollments(self, experiment_id: str) -> list[ForwardTradeEnrollment]:
        return sorted(
            (item for item in self.enrollments.values() if item.experiment_id == experiment_id),
            key=lambda item: (item.entry_time, item.enrollment_id),
        )

    async def save_result(self, value: ForwardTradeResult) -> bool:
        async with self._lock:
            return self._put(self.results, value.enrollment_id, value)

    async def get_result(self, enrollment_id: str) -> ForwardTradeResult | None:
        return self.results.get(enrollment_id)

    async def list_results(self, experiment_id: str) -> list[ForwardTradeResult]:
        enrollments = {item.enrollment_id for item in await self.list_enrollments(experiment_id)}
        return sorted(
            (item for key, item in self.results.items() if key in enrollments),
            key=lambda item: (item.exit_time, item.result_id),
        )

    async def save_autopsy_link(self, value: ForwardAutopsyLink) -> bool:
        async with self._lock:
            return self._put(self.autopsy_links, value.link_id, value)

    async def list_autopsy_links(self, experiment_id: str) -> list[ForwardAutopsyLink]:
        enrollments = {item.enrollment_id for item in await self.list_enrollments(experiment_id)}
        return sorted(
            (item for item in self.autopsy_links.values() if item.enrollment_id in enrollments),
            key=lambda item: (item.created_at, item.link_id),
        )

    async def save_milestone(self, value: ForwardMilestone) -> bool:
        async with self._lock:
            return self._put(self.milestones, value.milestone_id, value)

    async def list_milestones(self, experiment_id: str) -> list[ForwardMilestone]:
        return sorted(
            (item for item in self.milestones.values() if item.experiment_id == experiment_id),
            key=lambda item: item.completed_trades,
        )

    async def append_audit(self, value: ForwardAuditEvent) -> bool:
        async with self._lock:
            return self._put(self.audit, value.audit_id, value)

    async def list_audit(self, experiment_id: str) -> list[ForwardAuditEvent]:
        return sorted(
            (item for item in self.audit.values() if item.experiment_id == experiment_id),
            key=lambda item: (item.occurred_at, item.audit_id),
        )

