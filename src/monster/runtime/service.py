from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Callable
from uuid import uuid4

from monster.runtime.models import (
    ReconciliationStatus,
    RuntimeState,
    RuntimeStatus,
    ShutdownType,
    StartupMode,
)
from monster.runtime.compatibility import (
    RuntimeCompatibilityEvidence,
    SchemaCompatibilityPolicy,
)
from monster.runtime.repository import RuntimeRepository


class InvalidRuntimeTransition(RuntimeError):
    pass


_ALLOWED: dict[RuntimeState, set[RuntimeState]] = {
    RuntimeState.STARTING: {RuntimeState.RECONCILING, RuntimeState.RECOVERY_REQUIRED, RuntimeState.STOPPING},
    RuntimeState.RECONCILING: {RuntimeState.BACKFILLING, RuntimeState.CATCHING_UP, RuntimeState.RECOVERY_REQUIRED, RuntimeState.STOPPING},
    RuntimeState.BACKFILLING: {RuntimeState.CATCHING_UP, RuntimeState.DEGRADED, RuntimeState.RECOVERY_REQUIRED, RuntimeState.RECOVERY_BLOCKED_RESOURCE, RuntimeState.STOPPING},
    RuntimeState.CATCHING_UP: {RuntimeState.LIVE, RuntimeState.DEGRADED, RuntimeState.RECOVERY_REQUIRED, RuntimeState.STOPPING},
    RuntimeState.LIVE: {RuntimeState.DEGRADED, RuntimeState.RECOVERY_REQUIRED, RuntimeState.STOPPING},
    RuntimeState.DEGRADED: {RuntimeState.LIVE, RuntimeState.RECOVERY_REQUIRED, RuntimeState.STOPPING},
    RuntimeState.RECOVERY_REQUIRED: {RuntimeState.RECONCILING, RuntimeState.STOPPING},
    RuntimeState.RECOVERY_BLOCKED_RESOURCE: {RuntimeState.BACKFILLING, RuntimeState.STOPPING},
    RuntimeState.STOPPING: {RuntimeState.STOPPED},
    RuntimeState.STOPPED: set(),
}


class RuntimeLifecycleService:
    def __init__(
        self,
        repository: RuntimeRepository,
        *,
        version: str,
        config_fingerprint: str,
        schema_revision: str | None = None,
        compatibility_evidence: RuntimeCompatibilityEvidence | None = None,
        schema_compatibility_policy: SchemaCompatibilityPolicy | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.repository = repository
        self.version = version
        self.config_fingerprint = config_fingerprint
        self.schema_revision = schema_revision
        self.compatibility_evidence = compatibility_evidence
        self.schema_compatibility_policy = (
            schema_compatibility_policy or SchemaCompatibilityPolicy()
        )
        self.clock = clock or (lambda: datetime.now(UTC))
        self.session_id = ""
        self.state = RuntimeState.STOPPED
        self.startup_mode = StartupMode.FIRST_START
        self.last_clean_shutdown: bool | None = None
        self.reconciliation_status = ReconciliationStatus.NOT_REQUIRED
        self.catchup_status = "NOT_STARTED"
        self.market_gap_summary: dict[str, Any] = {}
        self.backfill_progress: dict[str, Any] = {}
        self.warnings: list[str] = []
        self.started_at = self.clock()
        self.last_heartbeat = self.started_at
        self.compatibility_ok = True
        self.compatibility_reasons: list[str] = []
        self.metrics: dict[str, Any] = {}
        self.schema_compatibility: dict[str, Any] = {}

    async def start(self) -> StartupMode:
        previous = await self.repository.latest_session()
        compatibility_anchor = await self.repository.latest_live_session()
        if compatibility_anchor is None:
            compatibility_anchor = previous
        if previous is None:
            mode = StartupMode.FIRST_START
            last_clean = None
        elif previous.get("clean_shutdown") is True:
            mode = StartupMode.CLEAN_RESTART
            last_clean = True
        else:
            mode = StartupMode.UNCLEAN_RECOVERY
            last_clean = False
        self.compatibility_reasons = []
        if compatibility_anchor is not None:
            if compatibility_anchor.get("config_fingerprint") != self.config_fingerprint:
                self.compatibility_reasons.append("critical_config_fingerprint_mismatch")
            previous_schema = compatibility_anchor.get("schema_revision")
            decision = self.schema_compatibility_policy.evaluate(
                previous_schema, self.schema_revision, self.compatibility_evidence
            )
            self.schema_compatibility = {
                "from_revision": previous_schema,
                "to_revision": self.schema_revision,
                "compatible": decision.compatible,
                "reason": decision.reason,
                "compatibility_class": (
                    decision.transition.compatibility_class.value
                    if decision.transition is not None
                    else None
                ),
                "affected_domains": (
                    [item.value for item in decision.transition.affected_domains]
                    if decision.transition is not None
                    else []
                ),
                "manifest_fingerprint": (
                    decision.transition.manifest_fingerprint
                    if decision.transition is not None
                    else None
                ),
                "financial_runtime_compatible": (
                    decision.transition.financial_runtime_compatible
                    if decision.transition is not None
                    else decision.compatible
                ),
                "anchor_session_id": compatibility_anchor.get("session_id"),
            }
            if not decision.compatible and decision.reason is not None:
                self.compatibility_reasons.append(decision.reason)
        else:
            self.schema_compatibility = {
                "from_revision": None,
                "to_revision": self.schema_revision,
                "compatible": True,
                "reason": None,
                "compatibility_class": None,
                "affected_domains": [],
                "manifest_fingerprint": None,
                "financial_runtime_compatible": True,
                "anchor_session_id": None,
            }
        self.compatibility_ok = not self.compatibility_reasons
        now = self.clock()
        self.session_id = str(uuid4())
        self.state = RuntimeState.STARTING
        self.startup_mode = mode
        self.last_clean_shutdown = last_clean
        self.started_at = now
        self.last_heartbeat = now
        self.metrics = {
            "restart_kind": mode.value,
            "startup_recovery_duration_seconds": None,
            "time_to_live_seconds": None,
            "schema_compatibility": self.schema_compatibility,
        }
        await self.repository.create_session(
            {
                "session_id": self.session_id,
                "started_at": now,
                "last_heartbeat": now,
                "ended_at": None,
                "clean_shutdown": False,
                "shutdown_type": ShutdownType.UNKNOWN.value,
                "startup_mode": mode.value,
                "runtime_state": self.state.value,
                "reconciliation_status": self.reconciliation_status.value,
                "catchup_status": self.catchup_status,
                "market_gap_summary": {},
                "backfill_summary": {},
                "version": self.version,
                "config_fingerprint": self.config_fingerprint,
                "schema_revision": self.schema_revision,
            }
        )
        await self.repository.append_transition(self.session_id, self.state, occurred_at=now, detail={})
        return mode

    async def transition(self, target: RuntimeState, **detail: Any) -> None:
        if target is self.state:
            await self.heartbeat()
            return
        if target not in _ALLOWED.get(self.state, set()):
            raise InvalidRuntimeTransition(f"invalid runtime transition {self.state.value} -> {target.value}")
        now = self.clock()
        self.state = target
        self.last_heartbeat = now
        if target is RuntimeState.LIVE and self.metrics.get("time_to_live_seconds") is None:
            elapsed = (now - self.started_at).total_seconds()
            self.metrics["time_to_live_seconds"] = elapsed
            self.metrics["startup_recovery_duration_seconds"] = elapsed
        await self.repository.update_session(
            self.session_id,
            {"runtime_state": target.value, "last_heartbeat": now, **detail},
        )
        await self.repository.append_transition(self.session_id, target, occurred_at=now, detail=detail)

    async def heartbeat(self) -> None:
        now = self.clock()
        self.last_heartbeat = now
        await self.repository.update_session(self.session_id, {"last_heartbeat": now})

    async def set_reconciliation(self, status: ReconciliationStatus) -> None:
        self.reconciliation_status = status
        await self.repository.update_session(
            self.session_id, {"reconciliation_status": status.value}
        )

    async def stop_cleanly(self) -> None:
        if self.state not in {RuntimeState.STOPPING, RuntimeState.STOPPED}:
            await self.transition(RuntimeState.STOPPING)
        now = self.clock()
        if self.state is RuntimeState.STOPPING:
            await self.transition(RuntimeState.STOPPED)
        await self.repository.update_session(
            self.session_id,
            {
                "ended_at": now,
                "clean_shutdown": True,
                "shutdown_type": ShutdownType.CLEAN.value,
                "runtime_state": RuntimeState.STOPPED.value,
                "last_heartbeat": now,
            },
        )

    @property
    def allows_new_risk(self) -> bool:
        return self.state is RuntimeState.LIVE and self.reconciliation_status in {
            ReconciliationStatus.CONSISTENT,
            ReconciliationStatus.RECOVERED,
            ReconciliationStatus.NOT_REQUIRED,
        }

    def status(self) -> RuntimeStatus:
        return RuntimeStatus(
            runtime_state=self.state,
            startup_mode=self.startup_mode,
            session_id=self.session_id,
            started_at=self.started_at,
            last_heartbeat=self.last_heartbeat,
            last_clean_shutdown=self.last_clean_shutdown,
            reconciliation_status=self.reconciliation_status,
            catchup_status=self.catchup_status,
            market_gap_summary=self.market_gap_summary,
            backfill_progress=self.backfill_progress,
            live_ready=self.state is RuntimeState.LIVE,
            new_risk_allowed=self.allows_new_risk,
            version=self.version,
            config_fingerprint=self.config_fingerprint,
            schema_revision=self.schema_revision,
            warnings=tuple(self.warnings),
            metrics=self.metrics,
        )
