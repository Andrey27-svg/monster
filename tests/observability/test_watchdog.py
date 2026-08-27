from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from monster.observability.models import WatchdogInput
from monster.observability.service import DecisionFunnelService, build_watchdog
from tests.observability.test_funnel import NOW, event, service_with


async def funnel(*events, state="COLLECTING"):
    value = await (await service_with(*events)).snapshot(
        now=NOW, runtime_started_at=NOW - timedelta(hours=1)
    )
    return value.model_copy(update={"experiment_state": state})


def health(**updates):
    values = {
        "now": NOW,
        "runtime_state": "LIVE",
        "runtime_started_at": NOW - timedelta(hours=1),
        "database_healthy": True,
        "market_connected": True,
        "candles_fresh": True,
        "features_fresh": True,
        "scanner_available": True,
        "decision_component_wired": True,
        "risk_reachable": True,
        "forward_enrollment_available": True,
    }
    values.update(updates)
    return WatchdogInput(**values)


@pytest.mark.asyncio
async def test_decision_no_action_regularly_is_active_not_stalled():
    value = build_watchdog(await funnel(event()), health())
    assert value.verdict.value == "PIPELINE_ACTIVE"
    assert value.diagnosis_code == "NO_ENTRY_CONDITIONS"
    assert value.risk_engine == "IDLE"


@pytest.mark.asyncio
async def test_active_pipeline_with_candidate():
    value = build_watchdog(
        await funnel(event(action="OPEN_LONG", reasons=("scanner_candidate",))),
        health(),
    )
    assert value.verdict.value == "PIPELINE_ACTIVE"
    assert value.diagnosis_code == "CANDIDATE_FLOW_OBSERVED"


@pytest.mark.asyncio
async def test_pipeline_technically_stalled():
    value = build_watchdog(await funnel(event(10)), health())
    assert value.verdict.value == "PIPELINE_STALLED"
    assert value.diagnosis_code == "DECISION_EVALUATION_STALE"


@pytest.mark.asyncio
async def test_missing_live_decision_wiring_is_stalled_after_grace():
    value = build_watchdog(await funnel(), health(decision_component_wired=False))
    assert value.verdict.value == "PIPELINE_STALLED"
    assert value.diagnosis_code == "DECISION_RUNTIME_NOT_WIRED"


@pytest.mark.asyncio
async def test_stopped_live_decision_coordinator_is_stalled():
    value = build_watchdog(
        await funnel(event()),
        health(decision_component_running=False),
    )
    assert value.verdict.value == "PIPELINE_STALLED"
    assert value.diagnosis_code == "DECISION_RUNTIME_STOPPED"
    assert value.decision_engine == "STOPPED"


@pytest.mark.asyncio
@pytest.mark.parametrize(("updates", "code"), (
    ({"market_connected": False}, "BLOCKING_DEPENDENCY_DEGRADED"),
    ({"candles_fresh": False}, "BLOCKING_DEPENDENCY_DEGRADED"),
    ({"features_fresh": False}, "BLOCKING_DEPENDENCY_DEGRADED"),
    ({"database_healthy": False}, "BLOCKING_DEPENDENCY_DEGRADED"),
    ({"runtime_state": "RECOVERY_REQUIRED"}, "BLOCKING_DEPENDENCY_DEGRADED"),
))
async def test_dependency_degradation(updates, code):
    value = build_watchdog(await funnel(event()), health(**updates))
    assert value.verdict.value == "DEGRADED"
    assert value.diagnosis_code == code


@pytest.mark.asyncio
async def test_experiment_not_collecting_is_degraded():
    value = build_watchdog(await funnel(event(), state="PAUSED"), health())
    assert value.verdict.value == "DEGRADED"
    assert "experiment_not_collecting:PAUSED" in value.blocking_warnings


@pytest.mark.asyncio
async def test_db_unknown_is_insufficient_data():
    value = build_watchdog(await funnel(event()), health(database_healthy=None))
    assert value.verdict.value == "INSUFFICIENT_DATA"


@pytest.mark.asyncio
async def test_startup_without_decisions_is_expected_idle():
    started = NOW - timedelta(seconds=30)
    value = build_watchdog(
        await funnel(),
        health(runtime_started_at=started),
    )
    assert value.verdict.value == "PIPELINE_IDLE_EXPECTED"


def test_no_provider_or_llm_dependency_in_watchdog_module():
    import monster.observability.service as module

    names = set(module.__dict__)
    assert "OpenAI" not in names
    assert "MarketDataProvider" not in names
