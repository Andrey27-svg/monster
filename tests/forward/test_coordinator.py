from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from monster.forward.live import ForwardCollectionCoordinator
from monster.forward.models import ExperimentState
from monster.paper.models import PaperAction, PaperFill, PositionState, PositionStatus
from monster.forward.repository import InMemoryForwardRepository
from monster.forward.service import ForwardValidationService
from monster.market.models import Symbol
from tests.forward.test_service import T0, candidate, collecting_service, snapshot


def fill(action=PaperAction.OPEN_LONG, *, transaction="open", timestamp=T0 + timedelta(minutes=1)):
    return PaperFill(
        transaction_id=transaction, command_id="decision-1", account_id="default",
        position_id="trade-1", timestamp=timestamp, action=action, symbol=Symbol.BTC_USDT,
        market_price_usdt=Decimal("100"), execution_price_usdt=Decimal("100"),
        rub_per_usdt=Decimal("80"), requested_notional_rub=Decimal("100"),
        spread_cost_rub=Decimal("0.05"), slippage_cost_rub=Decimal("0.05"),
        fee_rub=Decimal("0.1"), quantity=Decimal("0.0125"),
        balance_before=Decimal("1000"), balance_after=Decimal("899.9"),
        realized_pnl_rub=Decimal("0"), execution_data_source="binance_orderbook",
    )


def position(status=PositionStatus.OPEN):
    closed = T0 + timedelta(minutes=6) if status is PositionStatus.CLOSED else None
    return PositionState(
        position_id="trade-1", account_id="default", thesis_id="thesis-1",
        symbol=Symbol.BTC_USDT, opened_at=T0 + timedelta(minutes=1),
        average_entry_price=Decimal("100"), quantity=Decimal("0") if closed else Decimal("0.0125"),
        initial_notional=Decimal("100"), current_notional=Decimal("0") if closed else Decimal("100"),
        realized_pnl=Decimal("2.2") if closed else Decimal("0"),
        fees_paid=Decimal("0.2") if closed else Decimal("0.1"), status=status,
        closed_at=closed,
    )


class Paper:
    def __init__(self):
        self.fills = [fill()]
        self.positions = [position()]

    async def list_fills(self): return self.fills
    async def list_positions(self): return self.positions


class Snapshots:
    runtime = None

    async def candidate(self, value, *, environment, observed_at):
        del value, environment
        return (
            candidate().model_copy(update={"observed_at": observed_at}),
            snapshot().model_copy(update={"captured_at": observed_at}),
        )


def coordinator(service, paper, runner=None, config="0" * 64):
    return ForwardCollectionCoordinator(
        service, paper, Snapshots(), current_config_fingerprint=lambda: config,
        environment="development", autopsy_runner=runner,
        clock=lambda: T0 + timedelta(minutes=10), poll_interval_seconds=0.01,
    )


@pytest.mark.asyncio
async def test_crash_after_entry_reconciles_without_duplicate_enrollment():
    service, repo, experiment = await collecting_service()
    paper = Paper()
    await coordinator(service, paper).scan_once()
    await coordinator(service, paper).scan_once()  # reconstructed process state
    assert len(await repo.list_enrollments(experiment.experiment_id)) == 1
    assert len(await repo.list_results(experiment.experiment_id)) == 0


@pytest.mark.asyncio
async def test_partial_close_does_not_complete_denominator_until_position_closed():
    service, repo, experiment = await collecting_service()
    paper = Paper()
    await coordinator(service, paper).scan_once()
    paper.fills.append(fill(PaperAction.PARTIAL_CLOSE, transaction="partial", timestamp=T0 + timedelta(minutes=4)))
    await coordinator(service, paper).scan_once()
    assert len(await repo.list_results(experiment.experiment_id)) == 0
    paper.positions = [position(PositionStatus.CLOSED)]
    paper.fills.append(fill(PaperAction.CLOSE, transaction="close", timestamp=T0 + timedelta(minutes=6)))
    await coordinator(service, paper).scan_once()
    assert len(await repo.list_results(experiment.experiment_id)) == 1
    dataset = await service.dataset(experiment.experiment_id, generated_at=T0 + timedelta(minutes=7))
    assert dataset.items[0].current_status.value == "READY_FOR_AUTOPSY"


@pytest.mark.asyncio
async def test_crash_after_exit_resumes_autopsy_and_retry_is_audited():
    service, repo, experiment = await collecting_service()
    paper = Paper()
    paper.positions = [position(PositionStatus.CLOSED)]
    paper.fills.append(fill(PaperAction.CLOSE, transaction="close", timestamp=T0 + timedelta(minutes=6)))
    await coordinator(service, paper).scan_once()  # persisted result, process dies before autopsy
    attempts = 0

    async def runner(enrollment, saved_position, now):
        nonlocal attempts
        del enrollment, saved_position, now
        attempts += 1
        if attempts == 1:
            raise RuntimeError("temporary evidence failure")
        return "autopsy-1", "experience-1"

    restarted = coordinator(service, paper, runner)
    first = await restarted.scan_once()
    second = await restarted.scan_once()
    links = await repo.list_autopsy_links(experiment.experiment_id)
    assert first["failures"] == 1 and second["autopsied"] == 1
    assert [item.state.value for item in links] == ["AUTOPSY_FAILED", "AUTOPSY_COMPLETE"]
    assert len(await repo.list_results(experiment.experiment_id)) == 1


@pytest.mark.asyncio
async def test_runtime_config_mismatch_pauses_instead_of_collecting_mixed_cohort():
    service, _, experiment = await collecting_service()
    counts = await coordinator(service, Paper(), config="f" * 64).scan_once()
    current = await service.repository.latest_experiment(experiment.experiment_id)
    assert current.state is ExperimentState.PAUSED
    assert counts["failures"] == 1
