from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from monster.forward.models import ExperimentState
from monster.market.models import Symbol
from monster.observability.coverage import ForwardCoverageService
from monster.observability.coverage_models import (
    CoverageQuality,
    ProvenanceEvidence,
    RuntimeSessionEvidence,
    RuntimeTransitionEvidence,
)
from monster.observability.coverage_repository import InMemoryCoverageEvidenceRepository
from monster.observability.models import FunnelDecisionEvent, MetricAvailability
from monster.observability.repository import InMemoryFunnelEventRepository
from monster.runtime.models import IngestionMode, RuntimeState


T0 = datetime(2026, 8, 10, 0, 0, tzinfo=UTC)
SYMBOLS = tuple(Symbol)


class ForwardView:
    def __init__(self, *, completed=0, open_trades=0):
        self.experiment = SimpleNamespace(
            experiment_id="forward-1",
            state=ExperimentState.COLLECTING,
            created_at=T0,
            sealed_at=T0,
            account_id="default",
            universe=SYMBOLS,
        )
        total = completed + open_trades
        self.enrollments = [
            SimpleNamespace(enrollment_id=f"e-{index}", eligible=True)
            for index in range(total)
        ]
        self.results = [
            SimpleNamespace(enrollment_id=f"e-{index}") for index in range(completed)
        ]
        self.write_calls = 0

    async def list_experiments(self):
        return [self.experiment]

    async def list_enrollments(self, experiment_id):
        return list(self.enrollments)

    async def list_results(self, experiment_id):
        return list(self.results)


def session(
    identifier: str,
    start: datetime,
    end: datetime,
    *,
    clean: bool = True,
    ended: bool = True,
):
    return RuntimeSessionEvidence(
        session_id=identifier,
        started_at=start,
        last_heartbeat=end,
        ended_at=end if ended else None,
        clean_shutdown=clean,
        startup_mode="CLEAN_RESTART" if clean else "UNCLEAN_RECOVERY",
    )


def transition(identifier: str, state: RuntimeState, at: datetime):
    return RuntimeTransitionEvidence(
        session_id=identifier, state=state.value, occurred_at=at
    )


def decisions(at: datetime, symbols=SYMBOLS):
    return tuple(
        FunnelDecisionEvent(
            timestamp=at,
            symbol=symbol.value,
            action="NO_ACTION",
            confidence=Decimal("0"),
            reason_codes=("scanner_below_entry_state",),
            execution_status="NOT_EXECUTABLE",
        )
        for symbol in symbols
    )


async def snapshot(
    *,
    now,
    sessions=(),
    transitions=(),
    events=(),
    provenance=(),
    forward=None,
    window="all",
):
    return await ForwardCoverageService(
        InMemoryCoverageEvidenceRepository(
            sessions=sessions, transitions=transitions, provenance=provenance
        ),
        InMemoryFunnelEventRepository(events),
        forward or ForwardView(),
    ).snapshot(now=now, window=window)


@pytest.mark.asyncio
async def test_continuous_live_session_counts_only_live_duration():
    end = T0 + timedelta(hours=2)
    value = await snapshot(
        now=end,
        sessions=(session("s1", T0, end),),
        transitions=(transition("s1", RuntimeState.LIVE, T0),),
    )
    assert value.live_seconds.value == 7200
    assert value.offline_seconds.value == 0
    assert value.live_coverage_percentage.value == 100


@pytest.mark.asyncio
async def test_clean_offline_gap_is_calendar_gap_between_sessions():
    end = T0 + timedelta(hours=3)
    value = await snapshot(
        now=end,
        sessions=(
            session("s1", T0, T0 + timedelta(hours=1)),
            session("s2", T0 + timedelta(hours=2), end),
        ),
        transitions=(
            transition("s1", RuntimeState.LIVE, T0),
            transition("s2", RuntimeState.LIVE, T0 + timedelta(hours=2)),
        ),
    )
    assert value.live_seconds.value == 7200
    assert value.offline_seconds.value == 3600


@pytest.mark.asyncio
async def test_current_window_starts_at_latest_runtime_session():
    end = T0 + timedelta(hours=3)
    value = await snapshot(
        now=end,
        window="current",
        sessions=(
            session("s1", T0, T0 + timedelta(hours=1)),
            session("s2", T0 + timedelta(hours=2), end),
        ),
        transitions=(
            transition("s1", RuntimeState.LIVE, T0),
            transition("s2", RuntimeState.LIVE, T0 + timedelta(hours=2)),
        ),
    )
    assert value.window_start == T0 + timedelta(hours=2)
    assert value.calendar_seconds == 3600
    assert value.live_coverage_percentage.value == 100


@pytest.mark.asyncio
async def test_unclean_shutdown_ends_evidence_at_last_heartbeat():
    value = await snapshot(
        now=T0 + timedelta(hours=2),
        sessions=(session("s1", T0, T0 + timedelta(hours=1), clean=False, ended=False),),
        transitions=(transition("s1", RuntimeState.LIVE, T0),),
    )
    assert value.live_seconds.value == 3600
    assert value.offline_seconds.value == 3600


@pytest.mark.asyncio
async def test_backfill_after_offline_never_increases_live_duration():
    backfill = ProvenanceEvidence(
        ingestion_mode=IngestionMode.BACKFILLED.value,
        event_start=T0,
        event_end=T0 + timedelta(hours=1),
        event_count=60,
    )
    value = await snapshot(now=T0 + timedelta(hours=1), provenance=(backfill,))
    assert value.live_seconds.availability is MetricAvailability.NOT_AVAILABLE
    assert next(item for item in value.provenance if item.mode == "BACKFILLED").events == 60


@pytest.mark.asyncio
@pytest.mark.parametrize("state", (RuntimeState.RECONCILING, RuntimeState.BACKFILLING, RuntimeState.CATCHING_UP))
async def test_recovery_states_are_not_live(state):
    end = T0 + timedelta(minutes=10)
    value = await snapshot(
        now=end,
        sessions=(session("s1", T0, end),),
        transitions=(transition("s1", state, T0),),
    )
    assert value.live_seconds.value == 0
    assert value.decision.expected_cycles == 0
    metric = {
        RuntimeState.RECONCILING: value.recovering_seconds,
        RuntimeState.BACKFILLING: value.backfilling_seconds,
        RuntimeState.CATCHING_UP: value.catching_up_seconds,
    }[state]
    assert metric.value == 600


@pytest.mark.asyncio
async def test_live_without_complete_decisions_is_not_proven_financial_ready():
    end = T0 + timedelta(minutes=1)
    value = await snapshot(
        now=end,
        sessions=(session("s1", T0, end),),
        transitions=(transition("s1", RuntimeState.LIVE, T0),),
    )
    assert value.financial_ready_seconds.value == 0
    assert value.decision.coverage_percentage == 0


@pytest.mark.asyncio
async def test_live_with_all_symbols_is_proven_financial_ready():
    end = T0 + timedelta(minutes=1)
    value = await snapshot(
        now=end,
        sessions=(session("s1", T0, end),),
        transitions=(transition("s1", RuntimeState.LIVE, T0),),
        events=decisions(end - timedelta(microseconds=1000)),
    )
    assert value.financial_ready_seconds.value == 60
    assert value.decision.complete_cycles == 1
    assert value.decision.coverage_percentage == 100


@pytest.mark.asyncio
async def test_missing_decision_cycle_is_counted_only_while_live():
    end = T0 + timedelta(minutes=2)
    value = await snapshot(
        now=end,
        sessions=(session("s1", T0, end),),
        transitions=(transition("s1", RuntimeState.LIVE, T0),),
        events=decisions(T0 + timedelta(seconds=59, microseconds=999000)),
    )
    assert value.decision.expected_cycles == 2
    assert value.decision.complete_cycles == 1
    assert value.decision.missed_live_cycles == 1
    assert value.decision.coverage_percentage == 50


@pytest.mark.asyncio
async def test_partial_symbol_cycle_is_explicit():
    end = T0 + timedelta(minutes=1)
    value = await snapshot(
        now=end,
        sessions=(session("s1", T0, end),),
        transitions=(transition("s1", RuntimeState.LIVE, T0),),
        events=decisions(end - timedelta(microseconds=1000), SYMBOLS[:6]),
    )
    assert value.decision.observed_evaluations == 6
    assert value.decision.partial_cycles == 1
    assert value.decision.coverage_percentage == 50


@pytest.mark.asyncio
async def test_utc_hour_and_six_hour_buckets_are_deterministic():
    end = T0 + timedelta(hours=2)
    value = await snapshot(
        now=end,
        sessions=(session("s1", T0, end),),
        transitions=(transition("s1", RuntimeState.LIVE, T0),),
    )
    assert value.utc_hours[0].coverage_percentage == 100
    assert value.utc_hours[1].coverage_percentage == 100
    assert value.utc_hours[2].coverage_percentage is None
    assert value.utc_groups[0].coverage_percentage == 100


@pytest.mark.asyncio
async def test_weekday_and_weekend_are_separate():
    start = datetime(2026, 8, 8, 0, tzinfo=UTC)  # Saturday
    end = datetime(2026, 8, 11, 0, tzinfo=UTC)  # Tuesday
    forward = ForwardView()
    forward.experiment.created_at = start
    forward.experiment.sealed_at = start
    value = await snapshot(
        now=end,
        sessions=(session("s1", start, end),),
        transitions=(transition("s1", RuntimeState.LIVE, start),),
        forward=forward,
    )
    values = {item.label: item for item in value.weekday_weekend}
    assert values["WEEKEND"].calendar_seconds == 2 * 86400
    assert values["WEEKDAY"].calendar_seconds == 86400
    assert values["WEEKEND"].coverage_percentage == 100


@pytest.mark.asyncio
async def test_provenance_split_keeps_live_backfill_and_reconstructed_distinct():
    end = T0 + timedelta(minutes=1)
    rows = (
        ProvenanceEvidence(ingestion_mode="BACKFILLED", event_start=T0, event_end=end, event_count=12),
        ProvenanceEvidence(ingestion_mode="RECONSTRUCTED", event_start=T0, event_end=end, event_count=3),
    )
    value = await snapshot(
        now=end,
        sessions=(session("s1", T0, end),),
        transitions=(transition("s1", RuntimeState.LIVE, T0),),
        events=decisions(end - timedelta(microseconds=1000)),
        provenance=rows,
    )
    modes = {item.mode: item.events for item in value.provenance}
    assert modes == {"LIVE_OBSERVED": 12, "BACKFILLED": 12, "RECONSTRUCTED": 3}


@pytest.mark.asyncio
@pytest.mark.parametrize(("completed", "opened"), ((0, 0), (2, 1)))
async def test_forward_n_zero_and_positive_do_not_change_coverage(completed, opened):
    end = T0 + timedelta(minutes=1)
    forward = ForwardView(completed=completed, open_trades=opened)
    value = await snapshot(
        now=end,
        sessions=(session("s1", T0, end),),
        transitions=(transition("s1", RuntimeState.LIVE, T0),),
        events=decisions(end - timedelta(microseconds=1000)),
        forward=forward,
    )
    assert value.completed_trades == completed
    assert value.open_trades == opened
    assert forward.write_calls == 0


@pytest.mark.asyncio
async def test_insufficient_historical_telemetry_is_explicit():
    value = await snapshot(now=T0 + timedelta(hours=1))
    assert value.coverage_quality is CoverageQuality.INSUFFICIENT
    assert value.live_seconds.availability is MetricAvailability.NOT_AVAILABLE
    assert "RUNTIME_TRANSITION_TELEMETRY_NOT_AVAILABLE" in value.limitations


@pytest.mark.asyncio
async def test_coverage_service_is_read_only_and_preserves_financial_identity():
    end = T0 + timedelta(minutes=1)
    forward = ForwardView()
    original_id = forward.experiment.experiment_id
    await snapshot(
        now=end,
        sessions=(session("s1", T0, end),),
        transitions=(transition("s1", RuntimeState.LIVE, T0),),
        forward=forward,
    )
    assert forward.experiment.experiment_id == original_id
    assert forward.write_calls == 0
