from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from monster.decision.models import DecisionAuditRecord
from monster.experiment.fingerprint import deterministic_id, fingerprint
from monster.experiment.models import (
    DatasetRole,
    ExperimentSpec,
    IntegrityDisposition,
    IntegrityEvent,
    IntegrityResult,
    IntegritySeverity,
    IntegrityViolationType,
)
from monster.paper.models import PaperFill


class IntegrityAuditor:
    def __init__(self, spec: ExperimentSpec, *, monster_id: str, run_id: str) -> None:
        self.spec = spec
        self.monster_id = monster_id
        self.run_id = run_id
        self._events: list[IntegrityEvent] = []

    def record_partition_access(
        self, *, requested_role: DatasetRole, granted_role: DatasetRole
    ) -> None:
        severity = (
            IntegritySeverity.INFO
            if requested_role is granted_role
            else IntegritySeverity.CRITICAL
        )
        event_type = (
            IntegrityViolationType.PARTITION_ACCESS
            if severity is IntegritySeverity.INFO
            else IntegrityViolationType.PARTITION_LEAKAGE
        )
        self.record(
            event_type,
            severity,
            {"requested_role": requested_role.value, "granted_role": granted_role.value},
        )

    def verify_config(
        self,
        *,
        strategy_config: dict[str, Any],
        expected_strategy_fingerprint: str,
        risk_config: dict[str, Any],
    ) -> None:
        if fingerprint(strategy_config) != expected_strategy_fingerprint:
            self.record(
                IntegrityViolationType.CONFIG_MUTATION,
                IntegritySeverity.CRITICAL,
                {"config": "strategy"},
            )
        if fingerprint(risk_config) != self.spec.risk_config_fingerprint:
            self.record(
                IntegrityViolationType.CONFIG_MUTATION,
                IntegritySeverity.CRITICAL,
                {"config": "risk"},
            )

    def verify_execution(
        self, records: list[DecisionAuditRecord], fills: list[PaperFill]
    ) -> None:
        executed_transactions = {
            record.paper_transaction_id
            for record in records
            if record.execution_status == "EXECUTED"
            and record.paper_transaction_id is not None
            and record.risk_status in {"APPROVED", "REDUCED"}
        }
        unexplained = [
            fill.transaction_id
            for fill in fills
            if fill.transaction_id not in executed_transactions
        ]
        if unexplained:
            self.record(
                IntegrityViolationType.EXECUTION_RISK_MISMATCH,
                IntegritySeverity.CRITICAL,
                {"paper_transaction_ids": sorted(unexplained)},
            )
        decision_ids = [record.decision.decision_id for record in records]
        if len(decision_ids) != len(set(decision_ids)):
            self.record(
                IntegrityViolationType.DUPLICATE_INTENT,
                IntegritySeverity.CRITICAL,
                {"duplicate_decision_ids": True},
            )

    def record(
        self,
        event_type: IntegrityViolationType,
        severity: IntegritySeverity,
        details: dict[str, Any] | None = None,
    ) -> None:
        payload = {
            "experiment_id": self.spec.experiment_id,
            "run_id": self.run_id,
            "monster_id": self.monster_id,
            "event_type": event_type.value,
            "sequence": len(self._events),
            "details": details or {},
        }
        self._events.append(
            IntegrityEvent(
                event_id=deterministic_id("integrity-event", payload),
                experiment_id=self.spec.experiment_id,
                run_id=self.run_id,
                monster_id=self.monster_id,
                event_type=event_type,
                severity=severity,
                detected_at=datetime.now(UTC),
                details=details or {},
            )
        )

    def result(self) -> IntegrityResult:
        critical = sum(
            event.severity is IntegritySeverity.CRITICAL for event in self._events
        )
        warnings = sum(
            event.severity is IntegritySeverity.WARNING for event in self._events
        )
        disposition = (
            IntegrityDisposition.DISQUALIFIED
            if critical
            else IntegrityDisposition.WARNING
            if warnings
            else IntegrityDisposition.VALID
        )
        return IntegrityResult(
            disposition=disposition,
            events=tuple(self._events),
            penalty=Decimal(critical * 100 + warnings),
        )
