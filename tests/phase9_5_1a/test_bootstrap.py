from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from monster.forward.models import (
    CandidateOrigin, ExperimentState, ForwardEntrySnapshot, ForwardTradeCandidate,
    ForwardTradeResult,
)
from monster.forward.repository import InMemoryForwardRepository
from monster.forward.service import ForwardValidationService
from monster.integrity.bootstrap import (
    BOOTSTRAP_REASON, BOOTSTRAP_SOURCE, EXPECTED_REVISION,
    ForwardBootstrapExpectations, ForwardIntegrityBootstrapService,
)
from monster.integrity.models import ForwardTrialEventType, IntegrityStatus
from monster.integrity.repository import InMemoryForwardIntegrityRepository
from monster.integrity.service import ForwardIntegrityError, ForwardIntegrityService
from monster.market.models import Symbol


T0 = datetime(2026, 8, 11, 10, tzinfo=UTC)
APPLY_AT = datetime(2026, 8, 21, 8, tzinfo=UTC)


def components():
    keys = (
        "baseline", "feature", "scanner", "decision", "risk", "execution",
        "regime", "shock", "causal_protocol", "experience_taxonomy",
        "diagnostic", "intelligence_processing", "source_registry", "all",
    )
    return {key: "0" * 64 for key in keys}


def entry_snapshot(index, at):
    body = dict(
        snapshot_id=f"snapshot-{index}", as_of=at, captured_at=at,
        symbol=tuple(Symbol)[index % len(Symbol)], entry_price=Decimal("100"),
        feature_snapshot={"rsi": 60}, scanner_snapshot={"score": 70},
        decision_id=f"decision-{index}", decision_version="baseline-v1",
        decision_input_fingerprint=f"{index + 1:064x}", decision_reasons=("OK",),
        risk_decision_id=f"risk-{index}", risk_version="risk-v1",
        risk_status="APPROVED", approved_notional_rub=Decimal("100"),
        source_coverage_state="FULL_CONFIGURED", runtime_state="LIVE",
        component_fingerprints={"all": "0" * 64},
    )
    return ForwardEntrySnapshot(**body, fingerprint=f"{index + 100:064x}")


async def sample(count=2, *, autopsy=True):
    forward = InMemoryForwardRepository()
    service = ForwardValidationService(forward)
    experiment = await service.create_experiment(
        name="bootstrap", account_id="default", universe=tuple(Symbol),
        venues=("BINANCE_SPOT",), component_fingerprints=components(),
        baseline_version="baseline-v1", risk_version="risk-v1",
        code_version="test", schema_version="0025", created_at=T0,
    )
    await service.transition(experiment.experiment_id, ExperimentState.SEALED, at=T0, current_config_fingerprint="0" * 64)
    experiment = await service.transition(experiment.experiment_id, ExperimentState.COLLECTING, at=T0, current_config_fingerprint="0" * 64)
    for index in range(count):
        at = T0 + timedelta(minutes=index + 1)
        symbol = tuple(Symbol)[index % len(Symbol)]
        candidate = ForwardTradeCandidate(
            candidate_id=f"candidate-{index}", account_id="default", trade_id=f"trade-{index}",
            thesis_id=f"thesis-{index}", intent_id=f"intent-{index}",
            command_id=f"command-{index}", transaction_id=f"transaction-{index}",
            symbol=symbol, entry_time=at, origin=CandidateOrigin.LIVE_RUNTIME,
            execution_data_source="fixture", decision_version="baseline-v1",
            decision_execution_status="EXECUTED", risk_status="APPROVED",
            risk_reservation_status="EXECUTED", observed_at=at + timedelta(seconds=1),
            fingerprint=f"{index + 200:064x}",
        )
        enrollment = await service.enroll_candidate(
            experiment.experiment_id, candidate, entry_snapshot(index, at),
            current_config_fingerprint="0" * 64,
        )
        result = ForwardTradeResult(
            result_id=f"result-{index}", enrollment_id=enrollment.enrollment_id,
            experiment_id=experiment.experiment_id, trade_id=enrollment.trade_id,
            exit_time=at + timedelta(minutes=5), exit_reason="CLOSE",
            fill_transaction_ids=(f"fill-{index}",), gross_pnl_rub=Decimal("1.2"),
            fees_rub=Decimal("0.2"), net_pnl_rub=Decimal("1"), holding_seconds=300,
            initial_notional_rub=Decimal("100"), turnover_rub=Decimal("201"),
            financial_fingerprint=f"{index + 300:064x}",
            position_fingerprint=f"{index + 400:064x}",
            created_at=at + timedelta(minutes=5, seconds=1),
            fingerprint=f"{index + 500:064x}",
        )
        await service.save_result(enrollment, result)
        if autopsy:
            await service.record_autopsy(
                enrollment, at=at + timedelta(minutes=5, seconds=2), attempt=1,
                autopsy_id=f"autopsy-{index}", experience_id=f"experience-{index}",
            )
    integrity = InMemoryForwardIntegrityRepository()
    expectations = ForwardBootstrapExpectations(
        experiment_id=experiment.experiment_id,
        experiment_fingerprint=experiment.fingerprint,
        baseline_fingerprint=experiment.frozen.baseline_fingerprint,
        financial_config_fingerprint=experiment.config_fingerprint,
        expected_completed_count=count,
    )
    return forward, integrity, experiment, expectations


async def plan_for(count=2, *, autopsy=True):
    forward, integrity, experiment, expectations = await sample(count, autopsy=autopsy)
    service = ForwardIntegrityBootstrapService(forward, integrity)
    plan = await service.plan(expectations, db_revision=EXPECTED_REVISION, generated_at=APPLY_AT)
    return service, forward, integrity, experiment, expectations, plan


@pytest.mark.asyncio
async def test_dry_run_writes_nothing():
    _, _, integrity, _, _, plan = await plan_for()
    assert plan.can_apply
    assert await integrity.list_events(plan.experiment_id) == []
    assert await integrity.list_checkpoints(plan.experiment_id) == []


@pytest.mark.asyncio
async def test_happy_fixture_reads_exactly_11_source_identities():
    *_, plan = await plan_for(11)
    assert plan.source_result_count == 11
    assert plan.unique_enrollment_identities == 11
    assert plan.unique_trade_identities == 11
    assert plan.resulting_authoritative_n == 11


@pytest.mark.asyncio
async def test_exact_result_enrollment_linkage():
    *_, plan = await plan_for()
    assert not plan.missing_enrollments and not plan.orphan_results
    assert not plan.linkage_mismatches and not plan.excluded_results


@pytest.mark.asyncio
@pytest.mark.parametrize("field,reason", [
    ("experiment_id", "EXPERIMENT_NOT_FOUND"),
    ("experiment_fingerprint", "EXPERIMENT_FINGERPRINT_MISMATCH"),
    ("baseline_fingerprint", "BASELINE_FINGERPRINT_MISMATCH"),
    ("financial_config_fingerprint", "FINANCIAL_CONFIG_FINGERPRINT_MISMATCH"),
])
async def test_identity_and_fingerprint_gates(field, reason):
    forward, integrity, _, expectations = await sample()
    bad = expectations.model_copy(update={field: "wrong"})
    plan = await ForwardIntegrityBootstrapService(forward, integrity).plan(
        bad, db_revision=EXPECTED_REVISION, generated_at=APPLY_AT
    )
    assert any(item.startswith(reason) for item in plan.blocked_reasons)


@pytest.mark.asyncio
async def test_wrong_db_revision_blocks():
    service, _, _, _, expectations, _ = await plan_for()
    plan = await service.plan(expectations, db_revision="0024", generated_at=APPLY_AT)
    assert "DB_REVISION_MISMATCH:0024" in plan.blocked_reasons


@pytest.mark.asyncio
@pytest.mark.parametrize("mutation,reason", [
    ("duplicate", "DUPLICATE_RESULT_IDENTITY"),
    ("orphan", "ORPHAN_RESULT"),
    ("linkage", "RESULT_ENROLLMENT_LINKAGE_MISMATCH"),
])
async def test_corrupt_source_identity_blocks(mutation, reason):
    forward, integrity, _, expectations = await sample(1)
    original = await forward.list_results(expectations.experiment_id)
    if mutation == "duplicate":
        replacement = [original[0], original[0]]
    elif mutation == "orphan":
        replacement = [original[0].model_copy(update={"enrollment_id": "orphan"})]
    else:
        replacement = [original[0].model_copy(update={"trade_id": "wrong-trade"})]

    async def overridden(_experiment_id):
        return replacement

    forward.list_results = overridden  # type: ignore[method-assign]
    plan = await ForwardIntegrityBootstrapService(forward, integrity).plan(
        expectations, db_revision=EXPECTED_REVISION, generated_at=APPLY_AT
    )
    assert reason in plan.blocked_reasons


@pytest.mark.asyncio
async def test_unexpected_count_requires_explicit_acknowledgement():
    forward, integrity, _, expectations = await sample(2)
    wrong = expectations.model_copy(update={"expected_completed_count": 11})
    service = ForwardIntegrityBootstrapService(forward, integrity)
    blocked = await service.plan(wrong, db_revision=EXPECTED_REVISION, generated_at=APPLY_AT)
    acknowledged = await service.plan(
        wrong.model_copy(update={"acknowledged_completed_count": 2}),
        db_revision=EXPECTED_REVISION, generated_at=APPLY_AT,
    )
    assert any(item.startswith("UNEXPECTED_COMPLETED_COUNT") for item in blocked.blocked_reasons)
    assert acknowledged.can_apply


@pytest.mark.asyncio
@pytest.mark.parametrize("event_type", [ForwardTrialEventType.EXIT_FILLED, ForwardTrialEventType.TRADE_COMPLETED])
async def test_required_result_events_are_planned(event_type):
    *_, plan = await plan_for(2)
    assert sum(item.event_type is event_type for item in plan.planned_events) == 2


@pytest.mark.asyncio
async def test_autopsy_events_only_when_durable_link_exists():
    *_, with_links = await plan_for(2, autopsy=True)
    *_, without_links = await plan_for(2, autopsy=False)
    assert sum(item.event_type is ForwardTrialEventType.AUTOPSY_COMPLETED for item in with_links.planned_events) == 2
    assert not any(item.event_type in {ForwardTrialEventType.AUTOPSY_STARTED, ForwardTrialEventType.AUTOPSY_COMPLETED} for item in without_links.planned_events)


@pytest.mark.asyncio
async def test_no_invented_historical_events():
    *_, plan = await plan_for()
    allowed = {ForwardTrialEventType.EXIT_FILLED, ForwardTrialEventType.TRADE_COMPLETED,
               ForwardTrialEventType.AUTOPSY_STARTED, ForwardTrialEventType.AUTOPSY_COMPLETED}
    assert {item.event_type for item in plan.planned_events} <= allowed


@pytest.mark.asyncio
async def test_result_event_time_and_bootstrap_recorded_at_are_preserved():
    service, forward, _, experiment, _, plan = await plan_for(1)
    result = (await forward.list_results(experiment.experiment_id))[0]
    completed = next(item for item in plan.planned_events if item.event_type is ForwardTrialEventType.TRADE_COMPLETED)
    assert completed.event_time == result.exit_time
    assert completed.recorded_at == APPLY_AT
    assert completed.source == BOOTSTRAP_SOURCE and completed.reason == BOOTSTRAP_REASON


@pytest.mark.asyncio
async def test_first_apply_and_second_apply_are_idempotent():
    service, _, integrity, _, expectations, plan = await plan_for(2)
    first = await service.apply(expectations, db_revision=EXPECTED_REVISION, applied_at=APPLY_AT)
    second = await service.apply(expectations, db_revision=EXPECTED_REVISION, applied_at=APPLY_AT + timedelta(seconds=1))
    assert first.appended_events == plan.events_that_would_be_added == 8
    assert first.checkpoint_created
    assert second.appended_events == 0 and second.idempotent_noop
    assert not second.checkpoint_created
    assert len(await integrity.list_events(expectations.experiment_id)) == 8


@pytest.mark.asyncio
async def test_apply_authoritative_n_identity_equality_and_sequence():
    service, _, integrity, _, expectations, _ = await plan_for(11, autopsy=False)
    value = await service.apply(expectations, db_revision=EXPECTED_REVISION, applied_at=APPLY_AT)
    events = await integrity.list_events(expectations.experiment_id)
    assert value.snapshot.authoritative_n == 11
    assert value.identity_equality
    assert [item.sequence for item in events] == list(range(1, len(events) + 1))
    assert value.snapshot.duplicate_completed_events == 0


@pytest.mark.asyncio
async def test_bootstrap_checkpoint_is_verified_and_monotonic():
    service, _, integrity, _, expectations, _ = await plan_for()
    value = await service.apply(expectations, db_revision=EXPECTED_REVISION, applied_at=APPLY_AT)
    assert value.checkpoint.reason == "BOOTSTRAP_VERIFIED"
    assert value.checkpoint.authoritative_n == 2
    assert value.snapshot.status is IntegrityStatus.CONSISTENT
    assert value.snapshot.last_confirmed_n == 2 and value.snapshot.delta == 0
    assert len(await integrity.list_checkpoints(expectations.experiment_id)) == 1


@pytest.mark.asyncio
async def test_duplicate_completed_event_never_increases_authoritative_n():
    service, _, integrity, _, expectations, _ = await plan_for(1, autopsy=False)
    await service.apply(expectations, db_revision=EXPECTED_REVISION, applied_at=APPLY_AT)
    helper = ForwardIntegrityService(integrity)
    await helper.append(
        experiment_id=expectations.experiment_id,
        event_type=ForwardTrialEventType.TRADE_COMPLETED,
        event_time=APPLY_AT + timedelta(hours=1), recorded_at=APPLY_AT + timedelta(hours=1),
        source="SECOND_SOURCE", enrollment_id=(await service.forward.list_results(expectations.experiment_id))[0].enrollment_id,
        trade_id=(await service.forward.list_results(expectations.experiment_id))[0].trade_id,
    )
    assert (await helper.snapshot(expectations.experiment_id, record_checkpoint=False)).authoritative_n == 1


@pytest.mark.asyncio
async def test_post_checkpoint_disappearance_detects_n_regression():
    service, _, integrity, _, expectations, _ = await plan_for(1, autopsy=False)
    await service.apply(expectations, db_revision=EXPECTED_REVISION, applied_at=APPLY_AT)
    completed_id = next(key for key, item in integrity.events.items() if item.event_type is ForwardTrialEventType.TRADE_COMPLETED)
    integrity.events.pop(completed_id)
    value = await ForwardIntegrityService(integrity).snapshot(expectations.experiment_id, record_checkpoint=False)
    assert value.status is IntegrityStatus.INTEGRITY_ERROR_N_REGRESSION


@pytest.mark.asyncio
async def test_historical_n_13_is_not_fabricated():
    *_, plan = await plan_for(11)
    assert plan.resulting_authoritative_n == 11
    assert plan.resulting_authoritative_n != 13


@pytest.mark.asyncio
async def test_bootstrap_does_not_mutate_forward_financial_evidence():
    service, forward, _, experiment, expectations, _ = await plan_for(2)
    before = (
        await forward.list_enrollments(experiment.experiment_id),
        await forward.list_results(experiment.experiment_id),
    )
    await service.apply(expectations, db_revision=EXPECTED_REVISION, applied_at=APPLY_AT)
    after = (
        await forward.list_enrollments(experiment.experiment_id),
        await forward.list_results(experiment.experiment_id),
    )
    assert before == after


def test_maintenance_script_has_no_runtime_or_trading_activation():
    source = Path("scripts/bootstrap_forward_integrity.py").read_text(encoding="utf-8")
    for forbidden in ("uvicorn", "place_order", "OpenPaperOrder", "private_api", "forward_coordinator.run"):
        assert forbidden not in source
    assert "--apply" in source and "APPLY_VERIFIED_FORWARD_LEDGER_BOOTSTRAP" in source
