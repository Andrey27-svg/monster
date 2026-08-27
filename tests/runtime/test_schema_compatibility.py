from datetime import UTC, datetime, timedelta

from monster.runtime.compatibility import (
    ActiveForwardFingerprintEvidence,
    AffectedDomain,
    MigrationCompatibility,
    RuntimeCompatibilityEvidence,
    SchemaCompatibilityClass,
    SchemaCompatibilityPolicy,
)
from monster.runtime.models import ReconciliationStatus, RuntimeState
from monster.runtime.repository import InMemoryRuntimeRepository
from monster.runtime.service import RuntimeLifecycleService


NOW = datetime(2026, 8, 12, 12, 0, tzinfo=UTC)
FROM_REVISION = "20260811_0019"
TO_REVISION = "20260812_0020"
REQUIRED_COMPONENTS = (
    "feature",
    "scanner",
    "decision",
    "risk",
    "execution",
    "regime",
    "shock",
    "causal_protocol",
    "experience_taxonomy",
    "diagnostic",
    "intelligence_processing",
    "source_registry",
    "baseline",
    "all",
)


def evidence(*, mismatch: str | None = None) -> RuntimeCompatibilityEvidence:
    components = {key: f"{index:064x}" for index, key in enumerate(REQUIRED_COMPONENTS, 1)}
    financial = components["all"]
    active = ActiveForwardFingerprintEvidence(
        experiment_id="forward-1",
        experiment_fingerprint="a" * 64,
        payload_fingerprint=("b" * 64 if mismatch == "forward" else "a" * 64),
        financial_config_fingerprint=financial,
        component_fingerprints={key: value for key, value in components.items() if key != "all"},
    )
    return RuntimeCompatibilityEvidence(
        financial_config_fingerprint=("f" * 64 if mismatch == "financial" else financial),
        component_fingerprints=components,
        active_forward_experiments=(active,),
    )


async def clean_session(repository: InMemoryRuntimeRepository) -> None:
    runtime = RuntimeLifecycleService(
        repository,
        version="old",
        config_fingerprint="c" * 64,
        schema_revision=FROM_REVISION,
        clock=lambda: NOW,
    )
    await runtime.start()
    await runtime.transition(RuntimeState.RECONCILING)
    await runtime.set_reconciliation(ReconciliationStatus.CONSISTENT)
    await runtime.transition(RuntimeState.CATCHING_UP)
    await runtime.transition(RuntimeState.LIVE)
    await runtime.stop_cleanly()


async def test_approved_0019_to_0020_starts_after_reconciliation() -> None:
    repository = InMemoryRuntimeRepository()
    await clean_session(repository)
    runtime = RuntimeLifecycleService(
        repository,
        version="hotfix",
        config_fingerprint="c" * 64,
        schema_revision=TO_REVISION,
        compatibility_evidence=evidence(),
        clock=lambda: NOW + timedelta(minutes=1),
    )

    assert (await runtime.start()).value == "CLEAN_RESTART"
    assert runtime.compatibility_ok is True
    assert runtime.allows_new_risk is False
    assert runtime.schema_compatibility["compatibility_class"] == (
        "NON_FINANCIAL_ADDITIVE_COMPATIBLE_SCHEMA_CHANGE"
    )
    await runtime.transition(RuntimeState.RECONCILING)
    await runtime.set_reconciliation(ReconciliationStatus.CONSISTENT)
    assert runtime.allows_new_risk is False
    await runtime.transition(RuntimeState.CATCHING_UP)
    assert runtime.allows_new_risk is False
    await runtime.transition(RuntimeState.LIVE)
    assert runtime.allows_new_risk is True


async def test_unknown_schema_migration_fails_closed() -> None:
    repository = InMemoryRuntimeRepository()
    await clean_session(repository)
    runtime = RuntimeLifecycleService(
        repository,
        version="hotfix",
        config_fingerprint="c" * 64,
        schema_revision="20260813_0021",
        compatibility_evidence=evidence(),
    )

    await runtime.start()
    assert runtime.compatibility_ok is False
    assert runtime.compatibility_reasons == ["schema_revision_mismatch"]


def test_migration_marked_financial_fails_closed() -> None:
    transition = MigrationCompatibility.build(
        from_revision=FROM_REVISION,
        to_revision=TO_REVISION,
        compatibility_class=SchemaCompatibilityClass.FINANCIAL_STATE_INCOMPATIBLE,
        affected_domains=(AffectedDomain.FINANCIAL_RUNTIME,),
        reason="financial table changed",
        modified_relations=("ledger_entries",),
        financial_runtime_compatible=False,
    )
    decision = SchemaCompatibilityPolicy((transition,)).evaluate(
        FROM_REVISION, TO_REVISION, evidence()
    )

    assert decision.compatible is False
    assert decision.reason == "financial_state_incompatible_schema_change"


def test_financial_fingerprint_mismatch_fails_even_for_allowed_migration() -> None:
    decision = SchemaCompatibilityPolicy().evaluate(
        FROM_REVISION, TO_REVISION, evidence(mismatch="financial")
    )

    assert decision.compatible is False
    assert decision.reason == "financial_fingerprint_mismatch"


def test_active_forward_fingerprint_mismatch_fails_closed() -> None:
    decision = SchemaCompatibilityPolicy().evaluate(
        FROM_REVISION, TO_REVISION, evidence(mismatch="forward")
    )

    assert decision.compatible is False
    assert decision.reason == "active_forward_fingerprint_mismatch"


def test_missing_active_forward_evidence_fails_closed() -> None:
    current = evidence()
    decision = SchemaCompatibilityPolicy().evaluate(
        FROM_REVISION,
        TO_REVISION,
        RuntimeCompatibilityEvidence(
            financial_config_fingerprint=current.financial_config_fingerprint,
            component_fingerprints=current.component_fingerprints,
        ),
    )

    assert decision.compatible is False
    assert decision.reason == "active_forward_compatibility_evidence_missing"


def test_phase_9_5_1_0024_to_0025_is_explicitly_additive_only() -> None:
    decision = SchemaCompatibilityPolicy().evaluate(
        "20260820_0024", "20260821_0025", evidence()
    )
    assert decision.compatible is True
    assert decision.transition is not None
    assert decision.transition.affected_domains == (
        AffectedDomain.FORWARD_INTEGRITY_PUMP_QUALITY_RESEARCH_ONLY,
    )
    assert all(name.startswith("research_") for name in decision.transition.added_relations)
    assert not decision.transition.modified_relations


def test_phase_9_5_1_composite_0023_to_0025_is_explicitly_registered() -> None:
    decision = SchemaCompatibilityPolicy().evaluate(
        "20260818_0023", "20260821_0025", evidence()
    )
    assert decision.compatible is True
    assert len(decision.transition.added_relations) == 10


def test_phase_9_5_1_unknown_direct_transition_still_fails_closed() -> None:
    decision = SchemaCompatibilityPolicy().evaluate(
        "20260817_0021", "20260821_0025", evidence()
    )
    assert decision.compatible is False
    assert decision.reason == "schema_revision_mismatch"


async def test_clean_shutdown_and_compatible_additive_change_needs_no_manual_reconciliation() -> None:
    repository = InMemoryRuntimeRepository()
    await clean_session(repository)
    runtime = RuntimeLifecycleService(
        repository,
        version="hotfix",
        config_fingerprint="c" * 64,
        schema_revision=TO_REVISION,
        compatibility_evidence=evidence(),
    )

    await runtime.start()
    assert runtime.last_clean_shutdown is True
    assert runtime.compatibility_ok is True
    assert runtime.compatibility_reasons == []
    await runtime.transition(RuntimeState.RECONCILING)
    await runtime.set_reconciliation(ReconciliationStatus.CONSISTENT)
    assert runtime.state is RuntimeState.RECONCILING
    assert runtime.reconciliation_status is ReconciliationStatus.CONSISTENT


async def test_failed_new_revision_session_cannot_replace_last_live_anchor() -> None:
    repository = InMemoryRuntimeRepository()
    await clean_session(repository)
    failed = RuntimeLifecycleService(
        repository,
        version="hotfix",
        config_fingerprint="c" * 64,
        schema_revision=TO_REVISION,
        compatibility_evidence=evidence(mismatch="financial"),
        clock=lambda: NOW + timedelta(minutes=1),
    )
    await failed.start()
    await failed.transition(RuntimeState.RECONCILING)
    await failed.set_reconciliation(ReconciliationStatus.AMBIGUOUS)
    await failed.transition(RuntimeState.RECOVERY_REQUIRED)
    await failed.stop_cleanly()

    retry = RuntimeLifecycleService(
        repository,
        version="hotfix",
        config_fingerprint="c" * 64,
        schema_revision=TO_REVISION,
        compatibility_evidence=evidence(),
        clock=lambda: NOW + timedelta(minutes=2),
    )
    await retry.start()

    assert retry.compatibility_ok is True
    assert retry.schema_compatibility["from_revision"] == FROM_REVISION
    assert retry.schema_compatibility["compatibility_class"] == (
        "NON_FINANCIAL_ADDITIVE_COMPATIBLE_SCHEMA_CHANGE"
    )
