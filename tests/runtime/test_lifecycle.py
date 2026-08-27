from datetime import UTC, datetime, timedelta

import pytest

from monster.runtime.models import ReconciliationStatus, RuntimeState
from monster.runtime.repository import InMemoryRuntimeRepository
from monster.runtime.service import InvalidRuntimeTransition, RuntimeLifecycleService


NOW = datetime(2026, 8, 11, 12, 0, tzinfo=UTC)


async def test_first_start_and_clean_restart_are_durable() -> None:
    repository = InMemoryRuntimeRepository()
    first = RuntimeLifecycleService(
        repository, version="1", config_fingerprint="a" * 64, schema_revision="head", clock=lambda: NOW
    )
    assert (await first.start()).value == "FIRST_START"
    await first.transition(RuntimeState.RECONCILING)
    await first.set_reconciliation(ReconciliationStatus.CONSISTENT)
    await first.transition(RuntimeState.CATCHING_UP)
    await first.transition(RuntimeState.LIVE)
    await first.stop_cleanly()

    second = RuntimeLifecycleService(
        repository, version="1", config_fingerprint="a" * 64, schema_revision="head",
        clock=lambda: NOW + timedelta(minutes=1),
    )
    assert (await second.start()).value == "CLEAN_RESTART"
    assert second.last_clean_shutdown is True


async def test_unclosed_session_is_hard_kill_evidence() -> None:
    repository = InMemoryRuntimeRepository()
    dead = RuntimeLifecycleService(
        repository, version="1", config_fingerprint="a" * 64, clock=lambda: NOW
    )
    await dead.start()
    restarted = RuntimeLifecycleService(
        repository, version="1", config_fingerprint="a" * 64,
        clock=lambda: NOW + timedelta(hours=8),
    )
    assert (await restarted.start()).value == "UNCLEAN_RECOVERY"
    assert restarted.last_clean_shutdown is False


async def test_config_mismatch_fails_compatibility_check() -> None:
    repository = InMemoryRuntimeRepository()
    first = RuntimeLifecycleService(repository, version="1", config_fingerprint="a" * 64)
    await first.start()
    await first.stop_cleanly()
    second = RuntimeLifecycleService(repository, version="1", config_fingerprint="b" * 64)
    await second.start()
    assert second.compatibility_ok is False
    assert second.compatibility_reasons == ["critical_config_fingerprint_mismatch"]


async def test_new_risk_only_allowed_in_proven_live_state() -> None:
    repository = InMemoryRuntimeRepository()
    runtime = RuntimeLifecycleService(repository, version="1", config_fingerprint="a" * 64)
    await runtime.start()
    assert runtime.allows_new_risk is False
    await runtime.transition(RuntimeState.RECONCILING)
    await runtime.set_reconciliation(ReconciliationStatus.CONSISTENT)
    await runtime.transition(RuntimeState.CATCHING_UP)
    await runtime.transition(RuntimeState.LIVE)
    assert runtime.allows_new_risk is True


async def test_invalid_transition_is_rejected() -> None:
    runtime = RuntimeLifecycleService(
        InMemoryRuntimeRepository(), version="1", config_fingerprint="a" * 64
    )
    await runtime.start()
    with pytest.raises(InvalidRuntimeTransition):
        await runtime.transition(RuntimeState.LIVE)

