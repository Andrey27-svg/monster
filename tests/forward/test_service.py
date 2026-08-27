from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from monster.common.config import Settings
from monster.forward.models import (
    CandidateOrigin,
    EnrollmentStatus,
    ExclusionReason,
    ExperimentState,
    ForwardEntrySnapshot,
    ForwardTradeCandidate,
    ForwardTradeResult,
    HypothesisOutcome,
)
from monster.forward.protocol import frozen_component_fingerprints
from monster.forward.repository import InMemoryForwardRepository
from monster.forward.service import ForwardValidationService
from monster.market.models import Symbol


T0 = datetime(2026, 8, 11, 10, 0, tzinfo=UTC)


def components(suffix: str = "0") -> dict[str, str]:
    names = (
        "baseline", "feature", "scanner", "decision", "risk", "execution",
        "regime", "shock", "causal_protocol", "experience_taxonomy",
        "diagnostic", "intelligence_processing", "source_registry", "all",
    )
    return {name: (suffix * 64)[:64] for name in names}


def snapshot(*, as_of=T0 + timedelta(minutes=1), coverage="FULL_CONFIGURED"):
    payload = {
        "snapshot_id": "snapshot-1", "as_of": as_of, "captured_at": as_of,
        "symbol": Symbol.BTC_USDT, "entry_price": Decimal("100"),
        "feature_snapshot": {"close": 100}, "scanner_snapshot": {"score": 60},
        "decision_id": "decision-1", "decision_version": "baseline-v1",
        "decision_input_fingerprint": "a" * 64, "decision_reasons": ("OK",),
        "risk_decision_id": "risk-1", "risk_version": "risk-v1",
        "risk_status": "APPROVED", "approved_notional_rub": Decimal("100"),
        "source_coverage_state": coverage, "runtime_state": "LIVE",
        "component_fingerprints": {"all": "0" * 64},
    }
    return ForwardEntrySnapshot(**payload, fingerprint="b" * 64)


def candidate(
    index=1,
    *,
    entry=T0 + timedelta(minutes=1),
    origin=CandidateOrigin.LIVE_RUNTIME,
    config_status="EXECUTED",
):
    return ForwardTradeCandidate(
        candidate_id=f"00000000-0000-0000-0000-{index:012d}",
        account_id="default", trade_id=f"trade-{index}", thesis_id=f"thesis-{index}",
        intent_id=f"intent-{index}", command_id=f"decision-{index}",
        transaction_id=f"tx-{index}", symbol=Symbol.BTC_USDT, entry_time=entry,
        origin=origin, execution_data_source="binance_orderbook",
        decision_version="baseline-v1", decision_execution_status=config_status,
        risk_status="APPROVED", risk_reservation_status="EXECUTED",
        observed_at=entry + timedelta(seconds=1), fingerprint=f"{index:064x}"[-64:],
    )


def result(enrollment, index=1, pnl=Decimal("2")):
    payload = {
        "result_id": f"result-{index}", "enrollment_id": enrollment.enrollment_id,
        "experiment_id": enrollment.experiment_id, "trade_id": enrollment.trade_id,
        "exit_time": enrollment.entry_time + timedelta(minutes=5), "exit_reason": "CLOSE",
        "fill_transaction_ids": (f"tx-{index}", f"close-{index}"),
        "gross_pnl_rub": pnl + Decimal("0.2"), "fees_rub": Decimal("0.2"),
        "net_pnl_rub": pnl, "holding_seconds": 300,
        "initial_notional_rub": Decimal("100"), "turnover_rub": Decimal("202"),
        "financial_fingerprint": "c" * 64, "position_fingerprint": "d" * 64,
        "created_at": enrollment.entry_time + timedelta(minutes=5),
        "fingerprint": f"{index + 1000:064x}"[-64:],
    }
    return ForwardTradeResult(**payload)


async def collecting_service():
    repository = InMemoryForwardRepository()
    service = ForwardValidationService(repository)
    experiment = await service.create_experiment(
        name="test-forward", account_id="default", universe=tuple(Symbol),
        venues=("BINANCE_SPOT", "BYBIT_SPOT_SHADOW"), component_fingerprints=components(),
        baseline_version="baseline-v1", risk_version="risk-v1", code_version="test",
        schema_version="0019", created_at=T0,
    )
    await service.transition(experiment.experiment_id, ExperimentState.SEALED, at=T0, current_config_fingerprint="0" * 64)
    experiment = await service.transition(experiment.experiment_id, ExperimentState.COLLECTING, at=T0, current_config_fingerprint="0" * 64)
    return service, repository, experiment


@pytest.mark.asyncio
async def test_preregistration_must_be_sealed_before_collection():
    repo = InMemoryForwardRepository()
    service = ForwardValidationService(repo)
    experiment = await service.create_experiment(
        name="draft", account_id="default", universe=tuple(Symbol), venues=("BINANCE_SPOT",),
        component_fingerprints=components(), baseline_version="baseline-v1",
        risk_version="risk-v1", code_version="test", schema_version="0019", created_at=T0,
    )
    value = await service.enroll_candidate(experiment.experiment_id, candidate(), snapshot(), current_config_fingerprint="0" * 64)
    assert not value.eligible
    assert value.exclusion_reason is ExclusionReason.EXPERIMENT_NOT_SEALED


@pytest.mark.asyncio
async def test_eligible_forward_trade_is_enrolled_exactly_once():
    service, repo, experiment = await collecting_service()
    one = await service.enroll_candidate(experiment.experiment_id, candidate(), snapshot(), current_config_fingerprint="0" * 64)
    two = await service.enroll_candidate(experiment.experiment_id, candidate(), snapshot(), current_config_fingerprint="0" * 64)
    assert one == two and one.eligible
    assert len(await repo.list_enrollments(experiment.experiment_id)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("origin", "reason"),
    [(CandidateOrigin.REPLAY, ExclusionReason.REPLAY_TRADE),
     (CandidateOrigin.SYNTHETIC_TEST, ExclusionReason.SYNTHETIC_TEST),
     (CandidateOrigin.MANUAL_TEST, ExclusionReason.MANUAL_TEST_ACCOUNT)],
)
async def test_non_forward_origins_are_audited_but_excluded(origin, reason):
    service, _, experiment = await collecting_service()
    value = await service.enroll_candidate(experiment.experiment_id, candidate(origin=origin), snapshot(), current_config_fingerprint="0" * 64)
    assert value.exclusion_reason is reason


@pytest.mark.asyncio
async def test_pre_seal_trade_is_rejected_not_forward():
    service, _, experiment = await collecting_service()
    value = await service.enroll_candidate(
        experiment.experiment_id,
        candidate(entry=T0 - timedelta(seconds=1)),
        snapshot(as_of=T0 - timedelta(seconds=1)),
        current_config_fingerprint="0" * 64,
    )
    assert value.exclusion_reason is ExclusionReason.REJECTED_NOT_FORWARD


@pytest.mark.asyncio
async def test_future_snapshot_is_never_eligible():
    service, _, experiment = await collecting_service()
    value = await service.enroll_candidate(
        experiment.experiment_id, candidate(),
        snapshot(as_of=T0 + timedelta(minutes=2)), current_config_fingerprint="0" * 64,
    )
    assert value.exclusion_reason is ExclusionReason.CRITICAL_ENTRY_EVIDENCE_FAILURE


@pytest.mark.asyncio
async def test_config_mismatch_is_explicit_exclusion():
    service, _, experiment = await collecting_service()
    value = await service.enroll_candidate(experiment.experiment_id, candidate(), snapshot(), current_config_fingerprint="f" * 64)
    assert value.exclusion_reason is ExclusionReason.CONFIG_MISMATCH


@pytest.mark.asyncio
async def test_result_uses_distinct_gross_and_net_expectancy():
    service, _, experiment = await collecting_service()
    enrollment = await service.enroll_candidate(experiment.experiment_id, candidate(), snapshot(), current_config_fingerprint="0" * 64)
    await service.save_result(enrollment, result(enrollment))
    report = await service.report(experiment.experiment_id, as_of=T0 + timedelta(hours=1))
    assert report.gross_expectancy_rub == Decimal("2.2")
    assert report.net_expectancy_after_fees_rub == Decimal("2")
    assert report.return_fraction == Decimal("0.002")
    assert report.return_percent == Decimal("0.2")
    assert report.return_pct == report.return_fraction
    assert report.completed_trades == 1 and report.autopsy_pending == 1


@pytest.mark.asyncio
async def test_failed_autopsy_can_be_retried_without_losing_trade():
    service, repo, experiment = await collecting_service()
    enrollment = await service.enroll_candidate(experiment.experiment_id, candidate(), snapshot(), current_config_fingerprint="0" * 64)
    await service.save_result(enrollment, result(enrollment))
    failed = await service.record_autopsy(enrollment, at=T0 + timedelta(minutes=7), attempt=1, error=RuntimeError("offline"))
    completed = await service.record_autopsy(enrollment, at=T0 + timedelta(minutes=8), attempt=2, autopsy_id="autopsy", experience_id="experience")
    assert failed.state is EnrollmentStatus.AUTOPSY_FAILED
    assert completed.state is EnrollmentStatus.AUTOPSY_COMPLETE
    assert len(await repo.list_results(experiment.experiment_id)) == 1


@pytest.mark.asyncio
async def test_default_report_includes_losing_trade():
    service, _, experiment = await collecting_service()
    enrollment = await service.enroll_candidate(experiment.experiment_id, candidate(), snapshot(), current_config_fingerprint="0" * 64)
    await service.save_result(enrollment, result(enrollment, pnl=Decimal("-3")))
    report = await service.report(experiment.experiment_id, as_of=T0 + timedelta(hours=1))
    assert report.losses == 1 and report.net_pnl_rub == Decimal("-3")


@pytest.mark.asyncio
async def test_empty_external_evidence_is_not_claimed_as_no_event_under_healthy_coverage():
    service, _, experiment = await collecting_service()
    enrollment = await service.enroll_candidate(
        experiment.experiment_id, candidate(), snapshot(coverage="UNAVAILABLE"), current_config_fingerprint="0" * 64
    )
    assert enrollment.eligible
    report = await service.report(experiment.experiment_id, as_of=T0 + timedelta(hours=1))
    assert report.no_relevant_event_under_healthy_coverage == 0
    assert report.external_coverage_counts == {"UNAVAILABLE": 1}
    assert report.external_coverage_rates == {"UNAVAILABLE": Decimal("1")}
    assert report.insufficient_external_coverage == 1


@pytest.mark.asyncio
async def test_milestones_are_idempotent():
    service, repo, experiment = await collecting_service()
    for index in range(1, 11):
        enrollment = await service.enroll_candidate(
            experiment.experiment_id, candidate(index),
            snapshot().model_copy(update={"snapshot_id": f"snapshot-{index}"}),
            current_config_fingerprint="0" * 64,
        )
        await service.save_result(enrollment, result(enrollment, index=index))
    one = await service.update_milestones(experiment.experiment_id, at=T0 + timedelta(hours=2))
    two = await service.update_milestones(experiment.experiment_id, at=T0 + timedelta(hours=3))
    assert [item.completed_trades for item in one] == [10]
    assert two == () and len(await repo.list_milestones(experiment.experiment_id)) == 1


@pytest.mark.asyncio
async def test_hypotheses_remain_insufficient_before_n30():
    service, _, experiment = await collecting_service()
    report = await service.report(experiment.experiment_id, as_of=T0 + timedelta(hours=1))
    assert set(report.hypothesis_outcomes.values()) == {HypothesisOutcome.INSUFFICIENT_SAMPLE}
    assert report.sample_warning == "VERY_SMALL_SAMPLE"


@pytest.mark.asyncio
async def test_dataset_is_deterministic_except_generation_timestamp():
    service, _, experiment = await collecting_service()
    await service.enroll_candidate(experiment.experiment_id, candidate(), snapshot(), current_config_fingerprint="0" * 64)
    one = await service.dataset(experiment.experiment_id, generated_at=T0 + timedelta(hours=1))
    two = await service.dataset(experiment.experiment_id, generated_at=T0 + timedelta(hours=2))
    assert one.fingerprint == two.fingerprint
    assert one.items == two.items


def test_diagnostic_changes_do_not_change_financial_cohort_fingerprint():
    one = Settings(autopsy_max_workers=1)
    two = Settings(autopsy_max_workers=2)
    first = frozen_component_fingerprints(one)
    second = frozen_component_fingerprints(two)
    assert first["diagnostic"] != second["diagnostic"]
    assert first["all"] == second["all"]


def test_forward_gpu_is_rejected():
    with pytest.raises(ValueError, match="CPU-only"):
        Settings(forward_gpu_enabled=True)
