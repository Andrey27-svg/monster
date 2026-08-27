from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from typing import Sequence

from pydantic import Field

from monster.common.fingerprint import fingerprint
from monster.forward.models import EnrollmentStatus, ForwardAutopsyLink, ForwardTradeEnrollment, ForwardTradeResult
from monster.forward.repository import ForwardRepository
from monster.integrity.models import FrozenModel, ForwardIntegritySnapshot, ForwardNCheckpoint, ForwardTrialEvent, ForwardTrialEventType, IntegrityStatus
from monster.integrity.repository import ForwardIntegrityRepository
from monster.integrity.service import ForwardIntegrityError, ForwardIntegrityService


BOOTSTRAP_SOURCE = "FORWARD_INTEGRITY_BOOTSTRAP_VERIFIED_DB"
BOOTSTRAP_REASON = "BOOTSTRAPPED_FROM_EXISTING_IMMUTABLE_RESULT"
EXPECTED_REVISION = "20260821_0025"


class ForwardBootstrapExpectations(FrozenModel):
    experiment_id: str
    experiment_fingerprint: str
    baseline_fingerprint: str
    financial_config_fingerprint: str
    expected_completed_count: int = Field(ge=0)
    acknowledged_completed_count: int | None = Field(default=None, ge=0)


class ForwardBootstrapPlan(FrozenModel):
    experiment_id: str
    db_revision: str
    generated_at: datetime
    source_result_count: int
    unique_enrollment_identities: int
    unique_trade_identities: int
    duplicate_identities: tuple[str, ...]
    missing_enrollments: tuple[str, ...]
    orphan_results: tuple[str, ...]
    linkage_mismatches: tuple[str, ...]
    excluded_results: tuple[str, ...]
    existing_ledger_events_count: int
    existing_completed_identities: int
    planned_events: tuple[ForwardTrialEvent, ...]
    events_that_would_be_added: int
    resulting_authoritative_n: int
    resulting_status: IntegrityStatus
    expected_ledger_last_sequence: int
    expected_ledger_fingerprint: str
    identity_equality_after_apply: bool
    sequence_contiguous_after_apply: bool
    blocked_reasons: tuple[str, ...]

    @property
    def can_apply(self) -> bool:
        return not self.blocked_reasons


class ForwardBootstrapApplyResult(FrozenModel):
    plan: ForwardBootstrapPlan
    appended_events: int
    checkpoint: ForwardNCheckpoint | None
    checkpoint_created: bool
    snapshot: ForwardIntegritySnapshot
    identity_equality: bool
    idempotent_noop: bool


def _sequence_valid(events: Sequence[ForwardTrialEvent]) -> bool:
    values = [item.sequence for item in events]
    return values == list(range(1, len(values) + 1))


class ForwardIntegrityBootstrapService:
    """Explicit maintenance-only bootstrap from immutable forward evidence."""

    def __init__(
        self,
        forward: ForwardRepository,
        integrity: ForwardIntegrityRepository,
    ) -> None:
        self.forward = forward
        self.integrity = integrity
        self.integrity_service = ForwardIntegrityService(integrity)

    async def plan(
        self,
        expectations: ForwardBootstrapExpectations,
        *,
        db_revision: str,
        generated_at: datetime,
    ) -> ForwardBootstrapPlan:
        now = generated_at.astimezone(UTC)
        blocked: list[str] = []
        if db_revision != EXPECTED_REVISION:
            blocked.append(f"DB_REVISION_MISMATCH:{db_revision}")
        experiment = await self.forward.latest_experiment(expectations.experiment_id)
        if experiment is None:
            blocked.append("EXPERIMENT_NOT_FOUND")
            enrollments: list[ForwardTradeEnrollment] = []
            results: list[ForwardTradeResult] = []
            links: list[ForwardAutopsyLink] = []
        else:
            if experiment.experiment_id != expectations.experiment_id:
                blocked.append("EXPERIMENT_ID_MISMATCH")
            if experiment.fingerprint != expectations.experiment_fingerprint:
                blocked.append("EXPERIMENT_FINGERPRINT_MISMATCH")
            if experiment.frozen.baseline_fingerprint != expectations.baseline_fingerprint:
                blocked.append("BASELINE_FINGERPRINT_MISMATCH")
            if experiment.config_fingerprint != expectations.financial_config_fingerprint:
                blocked.append("FINANCIAL_CONFIG_FINGERPRINT_MISMATCH")
            enrollments = await self.forward.list_enrollments(expectations.experiment_id)
            results = await self.forward.list_results(expectations.experiment_id)
            links = await self.forward.list_autopsy_links(expectations.experiment_id)

        enrollment_by_id = {item.enrollment_id: item for item in enrollments}
        enrollment_counts = Counter(item.enrollment_id for item in results)
        trade_counts = Counter(item.trade_id for item in results)
        identity_counts = Counter((item.enrollment_id, item.trade_id) for item in results)
        duplicates = tuple(sorted(
            f"{enrollment_id}|{trade_id}" for (enrollment_id, trade_id), count in identity_counts.items()
            if count > 1
        ))
        missing = tuple(sorted(
            item.enrollment_id for item in results if item.enrollment_id not in enrollment_by_id
        ))
        orphans = tuple(sorted(item.result_id for item in results if item.enrollment_id not in enrollment_by_id))
        mismatches: list[str] = []
        excluded: list[str] = []
        for result in results:
            enrollment = enrollment_by_id.get(result.enrollment_id)
            if enrollment is None:
                continue
            if (
                result.experiment_id != expectations.experiment_id
                or enrollment.experiment_id != expectations.experiment_id
                or result.trade_id != enrollment.trade_id
            ):
                mismatches.append(result.result_id)
            if not enrollment.eligible:
                excluded.append(result.result_id)
        if duplicates or any(count > 1 for count in enrollment_counts.values()) or any(count > 1 for count in trade_counts.values()):
            blocked.append("DUPLICATE_RESULT_IDENTITY")
        if missing:
            blocked.append("MISSING_ENROLLMENT")
        if orphans:
            blocked.append("ORPHAN_RESULT")
        if mismatches:
            blocked.append("RESULT_ENROLLMENT_LINKAGE_MISMATCH")
        if excluded:
            blocked.append("EXCLUDED_RESULT")
        if len(results) != expectations.expected_completed_count:
            if expectations.acknowledged_completed_count != len(results):
                blocked.append(
                    f"UNEXPECTED_COMPLETED_COUNT:{len(results)}!=expected:{expectations.expected_completed_count}"
                )

        existing = await self.integrity.list_events(expectations.experiment_id)
        if not _sequence_valid(existing):
            blocked.append("LEDGER_SEQUENCE_INVALID")
        source_identities = {(item.enrollment_id, item.trade_id) for item in results}
        ledger_identities = self.integrity_service.authoritative_identities(existing)
        if not ledger_identities.issubset(source_identities):
            blocked.append("LEDGER_CONTAINS_INCOMPATIBLE_COMPLETED_IDENTITIES")
        completed_counts = Counter(
            (item.enrollment_id, item.trade_id) for item in existing
            if item.event_type is ForwardTrialEventType.TRADE_COMPLETED
        )
        if any(value > 1 for value in completed_counts.values()):
            blocked.append("LEDGER_DUPLICATE_COMPLETED_EVENTS")

        latest_links: dict[str, ForwardAutopsyLink] = {}
        for link in links:
            current = latest_links.get(link.enrollment_id)
            if current is None or (link.attempt, link.created_at, link.link_id) > (
                current.attempt, current.created_at, current.link_id
            ):
                latest_links[link.enrollment_id] = link
        existing_keys = {
            (item.event_type, item.enrollment_id, item.trade_id) for item in existing
        }
        planned: list[ForwardTrialEvent] = []
        sequence = max((item.sequence for item in existing), default=0)
        for result in sorted(results, key=lambda item: (item.exit_time, item.enrollment_id, item.result_id)):
            enrollment = enrollment_by_id.get(result.enrollment_id)
            if enrollment is None or not enrollment.eligible or result.trade_id != enrollment.trade_id:
                continue
            event_specs = [
                (ForwardTrialEventType.EXIT_FILLED, result.exit_time, BOOTSTRAP_REASON),
                (ForwardTrialEventType.TRADE_COMPLETED, result.exit_time, BOOTSTRAP_REASON),
            ]
            link = latest_links.get(result.enrollment_id)
            if link is not None:
                event_specs.append((
                    ForwardTrialEventType.AUTOPSY_STARTED,
                    link.created_at,
                    "BOOTSTRAPPED_FROM_EXISTING_DURABLE_AUTOPSY_LINK",
                ))
                if link.state is EnrollmentStatus.AUTOPSY_COMPLETE:
                    event_specs.append((
                        ForwardTrialEventType.AUTOPSY_COMPLETED,
                        link.created_at,
                        "BOOTSTRAPPED_FROM_EXISTING_DURABLE_AUTOPSY_LINK",
                    ))
            for event_type, event_time, reason in event_specs:
                key = (event_type, result.enrollment_id, result.trade_id)
                if key in existing_keys:
                    continue
                sequence += 1
                planned.append(self.integrity_service.build_event(
                    experiment_id=expectations.experiment_id,
                    event_type=event_type, event_time=event_time,
                    source=BOOTSTRAP_SOURCE, sequence=sequence,
                    enrollment_id=result.enrollment_id, trade_id=result.trade_id,
                    reason=reason, recorded_at=now,
                ))
                existing_keys.add(key)
        combined = [*existing, *planned]
        resulting_identities = self.integrity_service.authoritative_identities(combined)
        sequence_contiguous = _sequence_valid(combined)
        identity_equal = resulting_identities == source_identities
        if not sequence_contiguous:
            blocked.append("PLANNED_LEDGER_SEQUENCE_INVALID")
        if not identity_equal:
            blocked.append("RESULT_LEDGER_IDENTITY_MISMATCH_AFTER_PLAN")
        resulting_status = (
            IntegrityStatus.CONSISTENT if not blocked
            else IntegrityStatus.INTEGRITY_ERROR_RESULT_LEDGER_MISMATCH
        )
        return ForwardBootstrapPlan(
            experiment_id=expectations.experiment_id, db_revision=db_revision,
            generated_at=now, source_result_count=len(results),
            unique_enrollment_identities=len(enrollment_counts),
            unique_trade_identities=len(trade_counts), duplicate_identities=duplicates,
            missing_enrollments=missing, orphan_results=orphans,
            linkage_mismatches=tuple(sorted(mismatches)), excluded_results=tuple(sorted(excluded)),
            existing_ledger_events_count=len(existing),
            existing_completed_identities=len(ledger_identities),
            planned_events=tuple(planned), events_that_would_be_added=len(planned),
            resulting_authoritative_n=len(resulting_identities),
            resulting_status=resulting_status,
            expected_ledger_last_sequence=max((item.sequence for item in combined), default=0),
            expected_ledger_fingerprint=fingerprint([item.fingerprint for item in combined]),
            identity_equality_after_apply=identity_equal,
            sequence_contiguous_after_apply=sequence_contiguous,
            blocked_reasons=tuple(dict.fromkeys(blocked)),
        )

    async def apply(
        self,
        expectations: ForwardBootstrapExpectations,
        *, db_revision: str, applied_at: datetime,
    ) -> ForwardBootstrapApplyResult:
        plan = await self.plan(
            expectations, db_revision=db_revision, generated_at=applied_at
        )
        if not plan.can_apply:
            raise ForwardIntegrityError(
                "bootstrap blocked: " + ",".join(plan.blocked_reasons)
            )
        appended = 0
        for event in plan.planned_events:
            appended += int(await self.integrity.append_event(event))
        snapshot = await self.integrity_service.snapshot(
            expectations.experiment_id, now=applied_at, record_checkpoint=False
        )
        results = await self.forward.list_results(expectations.experiment_id)
        source_identities = {(item.enrollment_id, item.trade_id) for item in results}
        events = await self.integrity.list_events(expectations.experiment_id)
        identity_equal = self.integrity_service.authoritative_identities(events) == source_identities
        if snapshot.status is not IntegrityStatus.CONSISTENT or not identity_equal:
            raise ForwardIntegrityError("post-bootstrap integrity verification failed")
        existing_checkpoints = await self.integrity.list_checkpoints(expectations.experiment_id)
        checkpoint = next((
            item for item in reversed(existing_checkpoints)
            if item.reason == "BOOTSTRAP_VERIFIED"
            and item.authoritative_n == snapshot.authoritative_n
            and item.ledger_fingerprint == snapshot.ledger_fingerprint
        ), None)
        checkpoint_created = checkpoint is None
        if checkpoint is None:
            checkpoint = await self.integrity_service.record_checkpoint(
                expectations.experiment_id, now=applied_at,
                reason="BOOTSTRAP_VERIFIED",
                authoritative_n=snapshot.authoritative_n,
                ledger_last_sequence=snapshot.ledger_last_sequence,
                ledger_fingerprint=snapshot.ledger_fingerprint,
            )
        final_snapshot = await self.integrity_service.snapshot(
            expectations.experiment_id, now=applied_at, record_checkpoint=False
        )
        return ForwardBootstrapApplyResult(
            plan=plan, appended_events=appended, checkpoint=checkpoint,
            checkpoint_created=checkpoint_created,
            snapshot=final_snapshot, identity_equality=identity_equal,
            idempotent_noop=not plan.planned_events,
        )
