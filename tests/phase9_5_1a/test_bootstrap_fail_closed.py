from argparse import Namespace
from datetime import timedelta

import pytest

from monster.integrity.bootstrap import (
    EXPECTED_REVISION,
    ForwardIntegrityBootstrapService,
)
from monster.integrity.models import ForwardTrialEventType
from monster.integrity.service import ForwardIntegrityError, ForwardIntegrityService
from scripts import bootstrap_forward_integrity as maintenance
from tests.phase9_5_1a.test_bootstrap import APPLY_AT, plan_for, sample


@pytest.mark.asyncio
async def test_excluded_source_result_blocks() -> None:
    forward, integrity, _, expectations = await sample(1)
    enrollment = next(iter(forward.enrollments.values()))
    forward.enrollments[enrollment.enrollment_id] = enrollment.model_copy(
        update={"eligible": False}
    )
    plan = await ForwardIntegrityBootstrapService(forward, integrity).plan(
        expectations, db_revision=EXPECTED_REVISION, generated_at=APPLY_AT
    )
    assert "EXCLUDED_RESULT" in plan.blocked_reasons


@pytest.mark.asyncio
async def test_invalid_existing_sequence_blocks() -> None:
    service, _, integrity, _, expectations, _ = await plan_for(1, autopsy=False)
    result = (await service.forward.list_results(expectations.experiment_id))[0]
    event = ForwardIntegrityService(integrity).build_event(
        experiment_id=expectations.experiment_id,
        event_type=ForwardTrialEventType.EXIT_FILLED,
        event_time=result.exit_time,
        recorded_at=APPLY_AT,
        sequence=3,
        source="fixture",
        enrollment_id=result.enrollment_id,
        trade_id=result.trade_id,
    )
    integrity.events[event.event_id] = event
    plan = await service.plan(
        expectations, db_revision=EXPECTED_REVISION, generated_at=APPLY_AT
    )
    assert "LEDGER_SEQUENCE_INVALID" in plan.blocked_reasons


@pytest.mark.asyncio
async def test_incompatible_existing_completed_identity_blocks() -> None:
    service, _, integrity, _, expectations, _ = await plan_for(1, autopsy=False)
    event = ForwardIntegrityService(integrity).build_event(
        experiment_id=expectations.experiment_id,
        event_type=ForwardTrialEventType.TRADE_COMPLETED,
        event_time=APPLY_AT,
        recorded_at=APPLY_AT,
        sequence=1,
        source="fixture",
        enrollment_id="incompatible-enrollment",
        trade_id="incompatible-trade",
    )
    integrity.events[event.event_id] = event
    plan = await service.plan(
        expectations, db_revision=EXPECTED_REVISION, generated_at=APPLY_AT
    )
    assert "LEDGER_CONTAINS_INCOMPATIBLE_COMPLETED_IDENTITIES" in plan.blocked_reasons


@pytest.mark.asyncio
async def test_existing_duplicate_completed_facts_block() -> None:
    service, _, integrity, _, expectations, _ = await plan_for(1, autopsy=False)
    result = (await service.forward.list_results(expectations.experiment_id))[0]
    helper = ForwardIntegrityService(integrity)
    for sequence in (1, 2):
        event = helper.build_event(
            experiment_id=expectations.experiment_id,
            event_type=ForwardTrialEventType.TRADE_COMPLETED,
            event_time=APPLY_AT + timedelta(seconds=sequence),
            recorded_at=APPLY_AT + timedelta(seconds=sequence),
            sequence=sequence,
            source=f"fixture-{sequence}",
            enrollment_id=result.enrollment_id,
            trade_id=result.trade_id,
        )
        integrity.events[event.event_id] = event
    plan = await service.plan(
        expectations, db_revision=EXPECTED_REVISION, generated_at=APPLY_AT
    )
    assert "LEDGER_DUPLICATE_COMPLETED_EVENTS" in plan.blocked_reasons


@pytest.mark.asyncio
async def test_apply_refuses_a_blocked_plan_without_writes() -> None:
    service, _, integrity, _, expectations, _ = await plan_for(1)
    with pytest.raises(ForwardIntegrityError, match="DB_REVISION_MISMATCH"):
        await service.apply(
            expectations, db_revision="unknown", applied_at=APPLY_AT
        )
    assert not integrity.events and not integrity.checkpoints


@pytest.mark.asyncio
async def test_maintenance_apply_requires_exact_confirmation() -> None:
    with pytest.raises(SystemExit, match="--confirm must equal"):
        await maintenance.run(Namespace(apply=True, confirm="wrong"))


@pytest.mark.asyncio
async def test_maintenance_apply_refuses_when_port_8000_is_open(monkeypatch) -> None:
    monkeypatch.setattr(maintenance, "_port_open", lambda port=8000: True)
    with pytest.raises(SystemExit, match="port 8000 is in use"):
        await maintenance.run(
            Namespace(apply=True, confirm=maintenance.CONFIRMATION)
        )


@pytest.mark.parametrize(
    "forbidden",
    ("execute_open(", "execute_close(", "delete(", "uvicorn.run", "place_order("),
)
def test_read_only_forensics_has_no_financial_or_runtime_mutator(forbidden) -> None:
    source = maintenance.Path("scripts/audit_phase9_5_1a.py").read_text(
        encoding="utf-8"
    )
    assert forbidden not in source


def test_frozen_phase8_6_fingerprint_constants_are_unchanged() -> None:
    assert maintenance.EXPERIMENT_FINGERPRINT == (
        "bc57bb214150cd7a5718ebe907150fe12e32eb606501bfbe669b42231ff89021"
    )
    assert maintenance.BASELINE_FINGERPRINT == (
        "656b663e53a9dfa4041606648434aab1133168b0d83604cda0040cd229091445"
    )
    assert maintenance.FINANCIAL_CONFIG_FINGERPRINT == (
        "a414e48889bcedb869566a997ce6e7843756852959fdcc706345757c55b4d59d"
    )
