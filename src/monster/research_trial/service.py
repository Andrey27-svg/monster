from __future__ import annotations

import subprocess
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable
from uuid import NAMESPACE_URL, uuid5

from monster.common.fingerprint import fingerprint
from monster.research_trial.models import (
    EvidenceClass,
    EvidenceMarker,
    EnvironmentVerification,
    IntegrityStatus,
    InvalidationReason,
    ResearchTrial,
    ResearchTrialResult,
    TrialEvent,
    TrialStatus,
    VerificationReport,
    WorkingTreeState,
    utc_now,
)
from monster.research_trial.repository import FileResearchTrialRepository, ResearchTrialRepositoryError


class TrialLifecycleError(RuntimeError):
    pass


class TrialIntegrityError(RuntimeError):
    pass


@dataclass(frozen=True)
class GitState:
    commit: str
    working_tree_state: WorkingTreeState


ALLOWED_TRANSITIONS = {
    (TrialStatus.DRAFT, TrialStatus.SEALED),
    (TrialStatus.SEALED, TrialStatus.RUNNING),
    (TrialStatus.RUNNING, TrialStatus.COMPLETED),
    (TrialStatus.SEALED, TrialStatus.INVALIDATED),
    (TrialStatus.RUNNING, TrialStatus.INVALIDATED),
}


def inspect_git() -> GitState:
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    dirty = bool(subprocess.run(
        ["git", "status", "--porcelain"], check=True, capture_output=True, text=True
    ).stdout.strip())
    return GitState(commit=commit, working_tree_state=WorkingTreeState.DIRTY if dirty else WorkingTreeState.CLEAN)


class ResearchTrialService:
    def __init__(
        self,
        repository: FileResearchTrialRepository,
        *,
        now: Callable[[], datetime] = utc_now,
        git_state: Callable[[], GitState] = inspect_git,
    ) -> None:
        self.repository = repository
        self.now = now
        self.git_state = git_state

    def create(self, **values: Any) -> ResearchTrial:
        created_at = values.pop("created_at", self.now())
        config = values.get("config", {})
        values.setdefault("config_fingerprint", fingerprint(config))
        identity = {"created_at": created_at, "title": values.get("title"), "nonce": values.pop("nonce", None)}
        trial_id = values.pop("trial_id", str(uuid5(NAMESPACE_URL, f"monster:research-trial:{fingerprint(identity)}")))
        trial = ResearchTrial(trial_id=trial_id, created_at=created_at, status=TrialStatus.DRAFT, **values)
        event = self._event(trial, "created", None, TrialStatus.DRAFT, {"draft_fingerprint": fingerprint(trial)})
        self.repository.create(trial, event)
        return trial

    def update_draft(self, trial_id: str, **updates: Any) -> ResearchTrial:
        with self.repository.writer(trial_id):
            current = self.inspect(trial_id)
            if current.status is not TrialStatus.DRAFT:
                raise TrialLifecycleError("only DRAFT trials may be changed")
            forbidden = {"trial_id", "created_at", "status", "trial_fingerprint", "code_commit", "working_tree_state", "evidence_marker"}
            if forbidden.intersection(updates):
                raise TrialLifecycleError("draft identity or lifecycle fields cannot be changed")
            if "config" in updates:
                updates["config_fingerprint"] = fingerprint(updates["config"])
            updated = current.model_copy(update=updates)
            updated = ResearchTrial.model_validate(updated.model_dump(mode="python"))
            event = self._event(updated, "draft_updated", TrialStatus.DRAFT, TrialStatus.DRAFT, {"draft_fingerprint": fingerprint(updated)})
            self.repository.save_draft(updated, event)
            return updated

    def seal(self, trial_id: str) -> ResearchTrial:
        with self.repository.writer(trial_id):
            draft = self.inspect(trial_id)
            self._require_transition(draft.status, TrialStatus.SEALED)
            self._validate_for_seal(draft)
            git = self.git_state()
            if draft.evidence_class is EvidenceClass.SCIENTIFIC and git.working_tree_state is WorkingTreeState.DIRTY:
                raise TrialIntegrityError("scientific trial cannot be sealed on a dirty working tree")
            marker = EvidenceMarker.SCIENTIFIC_EVIDENCE if draft.evidence_class is EvidenceClass.SCIENTIFIC else EvidenceMarker.NON_SCIENTIFIC
            sealed_values = draft.model_copy(update={
                "code_commit": git.commit,
                "working_tree_state": git.working_tree_state,
                "evidence_marker": marker,
                "status": TrialStatus.SEALED,
            })
            sealed = sealed_values.model_copy(update={"trial_fingerprint": fingerprint(sealed_values.scientific_payload())})
            event = self._event(sealed, "sealed", TrialStatus.DRAFT, TrialStatus.SEALED, {"trial_fingerprint": sealed.trial_fingerprint})
            self.repository.write_sealed_new(sealed, event)
            return sealed

    def start(self, trial_id: str) -> ResearchTrial:
        with self.repository.writer(trial_id):
            trial = self.inspect(trial_id)
            self._require_transition(trial.status, TrialStatus.RUNNING)
            if trial.evidence_class is EvidenceClass.SCIENTIFIC:
                environment = self.verify_environment(trial_id)
                if not environment.reproducible:
                    raise TrialIntegrityError(f"scientific trial code environment mismatch: {', '.join(environment.issues)}")
            self.repository.append_event(trial_id, self._event(trial, "started", TrialStatus.SEALED, TrialStatus.RUNNING))
            return trial.model_copy(update={"status": TrialStatus.RUNNING})

    def complete(
        self,
        trial_id: str,
        *,
        primary_metric_name: str,
        primary_metric_value: Any,
        secondary_metrics: dict[str, Any] | None = None,
        artifact_references: tuple[str, ...] = (),
        integrity_status: IntegrityStatus = IntegrityStatus.VERIFIED,
    ) -> ResearchTrialResult:
        with self.repository.writer(trial_id):
            trial = self.inspect(trial_id)
            self._require_transition(trial.status, TrialStatus.COMPLETED)
            if primary_metric_name != trial.primary_metric:
                raise TrialIntegrityError("result primary metric does not match sealed trial")
            body = dict(
                trial_id=trial_id,
                trial_fingerprint=trial.trial_fingerprint,
                completed_at=self.now(),
                primary_metric_name=primary_metric_name,
                primary_metric_value=primary_metric_value,
                secondary_metrics=secondary_metrics or {},
                artifact_references=artifact_references,
                integrity_status=integrity_status,
            )
            result = ResearchTrialResult(**body, result_fingerprint=fingerprint(body))
            self.repository.write_result_new(result)
            self.repository.append_event(trial_id, self._event(trial, "completed", TrialStatus.RUNNING, TrialStatus.COMPLETED, {"result_fingerprint": result.result_fingerprint}))
            return result

    def invalidate(self, trial_id: str, *, reason: InvalidationReason, details: str = "") -> ResearchTrial:
        with self.repository.writer(trial_id):
            trial = self.inspect(trial_id)
            self._require_transition(trial.status, TrialStatus.INVALIDATED)
            self.repository.append_event(trial_id, self._event(trial, "invalidated", trial.status, TrialStatus.INVALIDATED, {"reason": reason.value, "details": details}))
            return trial.model_copy(update={"status": TrialStatus.INVALIDATED})

    def verify_environment(self, trial_id: str) -> EnvironmentVerification:
        trial = self.inspect(trial_id)
        try:
            current = self.git_state()
        except (OSError, subprocess.SubprocessError) as exc:
            return EnvironmentVerification(
                trial_id=trial_id, reproducible=False, expected_commit=trial.code_commit,
                issues=(f"GIT_STATE_UNAVAILABLE:{type(exc).__name__}",),
            )
        issues = []
        if current.commit != trial.code_commit:
            issues.append("CODE_COMMIT_MISMATCH")
        if current.working_tree_state is not WorkingTreeState.CLEAN:
            issues.append("WORKING_TREE_DIRTY")
        return EnvironmentVerification(
            trial_id=trial_id, reproducible=not issues, expected_commit=trial.code_commit,
            current_commit=current.commit, current_working_tree_state=current.working_tree_state,
            issues=tuple(issues),
        )

    def inspect(self, trial_id: str) -> ResearchTrial:
        events = self.repository.read_events(trial_id)
        status = events[-1].to_status if events else TrialStatus.DRAFT
        base = self.repository.read_sealed(trial_id) or self.repository.read_draft(trial_id)
        return base.model_copy(update={"status": status})

    def verify(self, trial_id: str) -> VerificationReport:
        issues: list[str] = []
        try:
            draft = self.repository.read_draft(trial_id)
            events = self.repository.read_events(trial_id)
        except (ResearchTrialRepositoryError, ValueError) as exc:
            return VerificationReport(trial_id=trial_id, valid=False, event_count=0, issues=(str(exc),))
        if self.repository.writer_lock_present(trial_id):
            issues.append("WRITER_LOCK_PRESENT")
        latest_draft_event = next(
            (event for event in reversed(events) if event.event_type in {"created", "draft_updated"}),
            None,
        )
        if latest_draft_event is None or latest_draft_event.details.get("draft_fingerprint") != fingerprint(draft):
            issues.append("DRAFT_FINGERPRINT_MISMATCH")
        previous = None
        status = None
        for index, event in enumerate(events, 1):
            if event.sequence != index:
                issues.append("EVENT_SEQUENCE_INVALID")
            if event.previous_event_hash != previous:
                issues.append("EVENT_PREVIOUS_HASH_MISMATCH")
            if fingerprint(event.hash_payload()) != event.event_hash:
                issues.append("EVENT_HASH_MISMATCH")
            if event.from_status != status and index != 1:
                issues.append("EVENT_FROM_STATUS_MISMATCH")
            if index == 1:
                if event.from_status is not None or event.to_status is not TrialStatus.DRAFT:
                    issues.append("INVALID_CREATED_EVENT")
            elif event.to_status != event.from_status and (event.from_status, event.to_status) not in ALLOWED_TRANSITIONS:
                issues.append("INVALID_STATE_TRANSITION")
            elif event.to_status == event.from_status and event.to_status is not TrialStatus.DRAFT:
                issues.append("INVALID_SAME_STATE_EVENT")
            status = event.to_status
            previous = event.event_hash
        sealed = None
        try:
            sealed = self.repository.read_sealed(trial_id)
            if sealed is not None:
                expected = fingerprint(sealed.scientific_payload())
                if expected != sealed.trial_fingerprint:
                    issues.append("TRIAL_FINGERPRINT_MISMATCH")
                sealed_event = next((event for event in events if event.event_type == "sealed"), None)
                if sealed_event is None or sealed_event.details.get("trial_fingerprint") != sealed.trial_fingerprint:
                    issues.append("SEALED_MANIFEST_EVENT_MISMATCH")
            elif status is not TrialStatus.DRAFT:
                issues.append("SEALED_MANIFEST_MISSING")
        except ValueError:
            issues.append("SEALED_MANIFEST_INVALID")
        result = None
        try:
            result = self.repository.read_result(trial_id)
            if result is not None:
                if sealed is None or result.trial_fingerprint != sealed.trial_fingerprint:
                    issues.append("RESULT_TRIAL_FINGERPRINT_MISMATCH")
                if fingerprint(result.fingerprint_payload()) != result.result_fingerprint:
                    issues.append("RESULT_FINGERPRINT_MISMATCH")
                completed_event = next((event for event in events if event.event_type == "completed"), None)
                if completed_event is None or completed_event.details.get("result_fingerprint") != result.result_fingerprint:
                    issues.append("RESULT_EVENT_MISMATCH")
            if status is TrialStatus.COMPLETED and result is None:
                issues.append("COMPLETED_RESULT_MISSING")
        except ValueError:
            issues.append("RESULT_INVALID")
        if draft.trial_id != trial_id or any(event.trial_id != trial_id for event in events):
            issues.append("TRIAL_ID_MISMATCH")
        return VerificationReport(
            trial_id=trial_id, valid=not issues, status=status, event_count=len(events),
            trial_fingerprint=sealed.trial_fingerprint if sealed else None,
            result_fingerprint=result.result_fingerprint if result else None,
            issues=tuple(dict.fromkeys(issues)),
        )

    def _event(self, trial: ResearchTrial, event_type: str, from_status: TrialStatus | None, to_status: TrialStatus, details: dict[str, Any] | None = None) -> TrialEvent:
        try:
            events = self.repository.read_events(trial.trial_id)
        except ResearchTrialRepositoryError:
            events = ()
        body = dict(
            sequence=len(events) + 1, trial_id=trial.trial_id, event_type=event_type,
            occurred_at=self.now(), from_status=from_status, to_status=to_status,
            details=details or {}, previous_event_hash=events[-1].event_hash if events else None,
        )
        return TrialEvent(**body, event_hash=fingerprint(body))

    @staticmethod
    def _require_transition(current: TrialStatus, target: TrialStatus) -> None:
        if (current, target) not in ALLOWED_TRANSITIONS:
            raise TrialLifecycleError(f"transition {current.value} -> {target.value} is forbidden")

    @staticmethod
    def _validate_for_seal(trial: ResearchTrial) -> None:
        required = {
            "research_question": trial.research_question,
            "hypothesis": trial.hypothesis,
            "strategy_id": trial.strategy_id,
            "strategy_version": trial.strategy_version,
            "dataset_reference": trial.dataset_reference,
            "primary_metric": trial.primary_metric,
            "success_criteria": trial.success_criteria,
            "failure_criteria": trial.failure_criteria,
            "protocol_version": trial.protocol_version,
        }
        missing = [name for name, value in required.items() if not str(value).strip()]
        if missing:
            raise TrialIntegrityError(f"required sealed fields are empty: {', '.join(missing)}")
        if not trial.universe:
            raise TrialIntegrityError("universe must be non-empty")
        if trial.period_start is None or trial.period_end is None or trial.period_start >= trial.period_end:
            raise TrialIntegrityError("period_start must be before period_end")
        if len(trial.dataset_fingerprint) != 64:
            raise TrialIntegrityError("dataset fingerprint must be a 64-character digest")
        if fingerprint(trial.config) != trial.config_fingerprint:
            raise TrialIntegrityError("config fingerprint mismatch")
