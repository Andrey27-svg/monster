from __future__ import annotations

import pytest

from monster.stress.catalog import phase_7_5_scenarios
from monster.stress.executor import DefaultStressExecutor
from monster.stress.models import ScenarioStatus, StressScenario
from monster.stress.repository import InMemoryStressAuditRepository
from monster.stress.runner import StressRunner


SCENARIOS = phase_7_5_scenarios()


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda item: item.scenario_id)
async def test_phase_7_5_safety_scenario_has_no_unresolved_failure(
    scenario: StressScenario,
) -> None:
    result = await DefaultStressExecutor()(scenario)

    assert result.status is not ScenarioStatus.FAIL
    assert result.scenario_fingerprint == scenario.scenario_fingerprint


async def test_full_suite_is_deterministic_bounded_and_audited() -> None:
    first_audit = InMemoryStressAuditRepository(max_entries=64)
    second_audit = InMemoryStressAuditRepository(max_entries=64)
    first = await StressRunner(DefaultStressExecutor(), audit=first_audit).run(SCENARIOS)
    second = await StressRunner(DefaultStressExecutor(), audit=second_audit).run(SCENARIOS)

    assert first == second
    assert first.scenario_count == 45
    assert first.status_counts == {
        "PASS": 42,
        "DEGRADED": 2,
        "NOT_APPLICABLE": 1,
    }
    assert first.peak_resident_scenarios == 1
    assert first.max_workers == 1
    assert first.gpu_enabled is False
    assert len(await first_audit.history()) == 45


def test_scenario_payload_and_config_mutation_break_fingerprint() -> None:
    scenario = SCENARIOS[0]
    payload = scenario.model_dump(mode="python")
    payload["events"][0]["parameters"] = {"hidden": "mutation"}

    with pytest.raises(ValueError, match="scenario fingerprint mismatch"):
        StressScenario.model_validate(payload)


async def test_bounded_audit_refuses_overflow_and_keeps_original_failure_visible() -> None:
    audit = InMemoryStressAuditRepository(max_entries=1)
    executor = DefaultStressExecutor()
    first = await executor(SCENARIOS[0])
    second = await executor(SCENARIOS[1])

    assert await audit.append(first) is True
    assert await audit.append(first) is False
    with pytest.raises(RuntimeError, match="capacity exhausted"):
        await audit.append(second)
    assert await audit.history() == (first,)
