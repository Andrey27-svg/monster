from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from monster.forward.models import ExperimentState
from monster.forward.repository import ForwardRepository
from monster.observability.coverage_models import (
    CoverageMetric,
    CoverageQuality,
    DecisionCoverage,
    ForwardCoverageSnapshot,
    HourCoverage,
    ProvenanceCoverage,
)
from monster.observability.coverage_repository import CoverageEvidenceRepository
from monster.observability.models import MetricAvailability
from monster.observability.repository import FunnelEventRepository
from monster.runtime.models import IngestionMode, RuntimeState


MINUTE = timedelta(minutes=1)
WINDOWS = {
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
}
RECOVERING_STATES = {
    RuntimeState.STARTING.value,
    RuntimeState.RECONCILING.value,
    RuntimeState.RECOVERY_REQUIRED.value,
    RuntimeState.RECOVERY_BLOCKED_RESOURCE.value,
}


@dataclass(frozen=True)
class _Interval:
    start: datetime
    end: datetime
    state: str

    @property
    def seconds(self) -> int:
        return max(0, int((self.end - self.start).total_seconds()))


def _available(value: float | int, source: str) -> CoverageMetric:
    return CoverageMetric(
        value=value, availability=MetricAvailability.AVAILABLE, source=source
    )


def _unavailable(source: str) -> CoverageMetric:
    return CoverageMetric(
        value=None, availability=MetricAvailability.NOT_AVAILABLE, source=source
    )


def _percentage(numerator: int, denominator: int) -> float | None:
    return round(numerator * 100.0 / denominator, 4) if denominator else None


def _merge(intervals: list[_Interval]) -> list[_Interval]:
    ordered = sorted((item for item in intervals if item.end > item.start), key=lambda item: item.start)
    result: list[_Interval] = []
    for item in ordered:
        if result and item.start <= result[-1].end and item.state == result[-1].state:
            result[-1] = _Interval(
                result[-1].start, max(result[-1].end, item.end), item.state
            )
        else:
            result.append(item)
    return result


def _union_seconds(intervals: list[_Interval]) -> int:
    generic = [_Interval(item.start, item.end, "ANY") for item in intervals]
    return sum(item.seconds for item in _merge(generic))


def _intersection_seconds(start: datetime, end: datetime, intervals: list[_Interval]) -> int:
    return sum(
        max(0, int((min(end, item.end) - max(start, item.start)).total_seconds()))
        for item in intervals
        if item.start < end and item.end > start
    )


def _contains(intervals: list[_Interval], start: datetime, end: datetime) -> bool:
    return any(item.start <= start and item.end >= end for item in intervals)


class ForwardCoverageService:
    """Read-only, no-lookback-invention coverage over durable Phase 8.6 evidence."""

    def __init__(
        self,
        telemetry: CoverageEvidenceRepository,
        decisions: FunnelEventRepository,
        forward: ForwardRepository,
    ) -> None:
        self.telemetry = telemetry
        self.decisions = decisions
        self.forward = forward

    async def snapshot(
        self,
        *,
        now: datetime,
        window: str = "all",
        experiment_id: str | None = None,
    ) -> ForwardCoverageSnapshot:
        now = now.astimezone(UTC)
        experiment = await self._experiment(experiment_id)
        sealed_at = (experiment.sealed_at or experiment.created_at).astimezone(UTC)
        sessions = await self.telemetry.list_sessions(start_at=sealed_at, end_at=now)
        if window == "current":
            latest_start = max((item.started_at for item in sessions), default=sealed_at)
            start = max(sealed_at, latest_start)
        elif window in WINDOWS:
            start = max(sealed_at, now - WINDOWS[window])
        elif window == "all":
            start = sealed_at
        else:
            raise ValueError(f"unsupported coverage window: {window}")

        sessions = tuple(
            item for item in sessions
            if item.started_at < now and (item.ended_at or item.last_heartbeat) > start
        )
        transitions = await self.telemetry.list_transitions(
            tuple(item.session_id for item in sessions)
        )
        state_intervals, session_intervals = self._runtime_intervals(
            sessions, transitions, start, now
        )
        live = _merge([item for item in state_intervals if item.state == RuntimeState.LIVE.value])
        calendar_seconds = max(0, int((now - start).total_seconds()))
        telemetry_available = bool(sessions and transitions)
        observed_seconds = _union_seconds(session_intervals)
        known_state_seconds = _union_seconds(state_intervals)
        offline_seconds = max(0, calendar_seconds - observed_seconds)
        unknown_seconds = max(0, observed_seconds - known_state_seconds)

        events = await self.decisions.list_events(
            experiment.account_id, start_at=start, end_at=now
        )
        decision = self._decision_coverage(
            events, live, start, now, tuple(item.value for item in experiment.universe)
        )
        proven_ready_seconds = decision.complete_cycles * 60
        provenance_rows = await self.telemetry.list_provenance(
            start_at=start, end_at=now
        )
        provenance = self._provenance(events, provenance_rows)
        hourly, groups, weekday = self._time_coverage(start, now, live)

        enrollments = await self.forward.list_enrollments(experiment.experiment_id)
        results = await self.forward.list_results(experiment.experiment_id)
        eligible = [item for item in enrollments if item.eligible]
        result_ids = {item.enrollment_id for item in results}
        quality, reason = self._quality(
            telemetry_available,
            _percentage(sum(item.seconds for item in live), calendar_seconds),
            decision.coverage_percentage,
            sum(bool(item.live_seconds) for item in hourly),
        )
        live_seconds = sum(item.seconds for item in live)
        limitations = [
            "FINANCIAL_READY_IS_A_CONSERVATIVE_LOWER_BOUND_FROM_COMPLETE_12_SYMBOL_DECISION_CYCLES",
            "LIVE_OBSERVED_PROVENANCE_IS_DERIVED_FROM_IMMUTABLE_LIVE_DECISION_AUDITS",
            "BACKFILLED_AND_RECONSTRUCTED_RECORDS_NEVER_INCREASE_LIVE_DURATION",
        ]
        if not telemetry_available:
            limitations.append("RUNTIME_TRANSITION_TELEMETRY_NOT_AVAILABLE")
        if unknown_seconds:
            limitations.append("INCOMPLETE_TRANSITIONS_INSIDE_RECORDED_RUNTIME_SESSION")

        duration_source = "runtime_sessions+runtime_transition_events"
        live_metric = _available(live_seconds, duration_source) if telemetry_available else _unavailable(duration_source)
        return ForwardCoverageSnapshot(
            generated_at=now,
            window=window,
            window_start=start,
            window_end=now,
            experiment_id=experiment.experiment_id,
            experiment_state=experiment.state.value,
            sealed_at=sealed_at,
            calendar_seconds=calendar_seconds,
            live_seconds=live_metric,
            offline_seconds=(
                _available(offline_seconds, duration_source)
                if telemetry_available else _unavailable(duration_source)
            ),
            degraded_seconds=self._state_metric(
                state_intervals, {RuntimeState.DEGRADED.value}, telemetry_available
            ),
            recovering_seconds=self._state_metric(
                state_intervals, RECOVERING_STATES, telemetry_available
            ),
            backfilling_seconds=self._state_metric(
                state_intervals, {RuntimeState.BACKFILLING.value}, telemetry_available
            ),
            catching_up_seconds=self._state_metric(
                state_intervals, {RuntimeState.CATCHING_UP.value}, telemetry_available
            ),
            financial_ready_seconds=(
                _available(proven_ready_seconds, "complete_live_decision_cycles")
                if decision.expected_cycles else _unavailable("complete_live_decision_cycles")
            ),
            live_coverage_percentage=(
                _available(_percentage(live_seconds, calendar_seconds) or 0.0, duration_source)
                if telemetry_available and calendar_seconds else _unavailable(duration_source)
            ),
            financial_ready_coverage_percentage=(
                _available(
                    _percentage(proven_ready_seconds, calendar_seconds) or 0.0,
                    "complete_live_decision_cycles",
                )
                if decision.expected_cycles and calendar_seconds
                else _unavailable("complete_live_decision_cycles")
            ),
            unknown_seconds=unknown_seconds,
            utc_hours=hourly,
            utc_groups=groups,
            weekday_weekend=weekday,
            provenance=provenance,
            decision=decision,
            completed_trades=len(results),
            open_trades=sum(item.enrollment_id not in result_ids for item in eligible),
            coverage_quality=quality,
            quality_reason=reason,
            limitations=tuple(limitations),
        )

    async def _experiment(self, experiment_id):
        values = await self.forward.list_experiments()
        if experiment_id is not None:
            selected = next((item for item in values if item.experiment_id == experiment_id), None)
        else:
            active = [
                item for item in values
                if item.state in {ExperimentState.SEALED, ExperimentState.COLLECTING, ExperimentState.PAUSED}
            ]
            selected = max(active or values, key=lambda item: (item.created_at, item.experiment_id), default=None)
        if selected is None:
            raise LookupError("No forward experiment found")
        return selected

    @staticmethod
    def _runtime_intervals(sessions, transitions, start, end):
        by_session: dict[str, list] = defaultdict(list)
        for item in transitions:
            by_session[item.session_id].append(item)
        ordered_sessions = sorted(sessions, key=lambda item: item.started_at)
        states: list[_Interval] = []
        evidence: list[_Interval] = []
        for index, session in enumerate(ordered_sessions):
            session_end = session.ended_at or session.last_heartbeat
            if index + 1 < len(ordered_sessions):
                session_end = min(session_end, ordered_sessions[index + 1].started_at)
            session_start = max(start, session.started_at)
            session_end = min(end, session_end)
            if session_end <= session_start:
                continue
            evidence.append(_Interval(session_start, session_end, "SESSION"))
            values = sorted(by_session[session.session_id], key=lambda item: item.occurred_at)
            for position, transition in enumerate(values):
                interval_start = max(session_start, transition.occurred_at)
                interval_end = session_end
                if position + 1 < len(values):
                    interval_end = min(interval_end, values[position + 1].occurred_at)
                if interval_end > interval_start:
                    states.append(_Interval(interval_start, interval_end, transition.state))
        return states, evidence

    @staticmethod
    def _state_metric(intervals, states, available):
        source = "runtime_transition_events"
        if not available:
            return _unavailable(source)
        return _available(
            _union_seconds([item for item in intervals if item.state in states]), source
        )

    @staticmethod
    def _decision_coverage(events, live, start, end, symbols):
        expected: list[datetime] = []
        cursor = start.replace(second=0, microsecond=0)
        if cursor < start:
            cursor += MINUTE
        while cursor + MINUTE <= end:
            if _contains(live, cursor, cursor + MINUTE):
                expected.append(cursor)
            cursor += MINUTE
        expected_set = set(expected)
        observed: dict[datetime, set[str]] = defaultdict(set)
        symbol_set = set(symbols)
        for item in events:
            bucket = item.timestamp.replace(second=0, microsecond=0)
            if bucket in expected_set and item.symbol in symbol_set:
                observed[bucket].add(item.symbol)
        expected_evaluations = len(expected) * len(symbols)
        observed_evaluations = sum(len(observed[item]) for item in expected)
        complete = sum(observed[item] == symbol_set for item in expected)
        partial = sum(bool(observed[item]) and observed[item] != symbol_set for item in expected)
        return DecisionCoverage(
            expected_cycles=len(expected),
            expected_evaluations=expected_evaluations,
            observed_evaluations=observed_evaluations,
            complete_cycles=complete,
            partial_cycles=partial,
            missed_live_cycles=len(expected) - complete,
            symbols_evaluated=tuple(sorted(set().union(*observed.values()) if observed else set())),
            coverage_percentage=_percentage(observed_evaluations, expected_evaluations),
        )

    @staticmethod
    def _provenance(events, rows):
        counts = Counter(item.ingestion_mode for item in rows)
        ranges = Counter(item.ingestion_mode for item in rows)
        event_counts = Counter()
        for item in rows:
            event_counts[item.ingestion_mode] += item.event_count
        live_events = {
            (item.timestamp.replace(second=0, microsecond=0), item.symbol)
            for item in events
        }
        event_counts[IngestionMode.LIVE_OBSERVED.value] = len(live_events)
        result = []
        for mode in IngestionMode:
            result.append(ProvenanceCoverage(
                mode=mode.value,
                events=event_counts[mode.value],
                ranges=ranges[mode.value],
                source=(
                    "decision_audits_live_trigger"
                    if mode is IngestionMode.LIVE_OBSERVED
                    else "market_provenance_ranges"
                ),
            ))
        return tuple(result)

    @staticmethod
    def _time_coverage(start, end, live):
        hour_calendar = Counter()
        hour_live = Counter()
        cursor = start
        while cursor < end:
            boundary = min(end, cursor.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
            seconds = max(0, int((boundary - cursor).total_seconds()))
            hour_calendar[cursor.hour] += seconds
            hour_live[cursor.hour] += _intersection_seconds(cursor, boundary, live)
            cursor = boundary
        hourly = tuple(
            HourCoverage(
                label=f"UTC {hour:02d}", calendar_seconds=hour_calendar[hour],
                live_seconds=hour_live[hour],
                coverage_percentage=_percentage(hour_live[hour], hour_calendar[hour]),
            )
            for hour in range(24)
        )
        groups = []
        for lower in range(0, 24, 6):
            denominator = sum(hour_calendar[value] for value in range(lower, lower + 6))
            numerator = sum(hour_live[value] for value in range(lower, lower + 6))
            groups.append(HourCoverage(
                label=f"{lower:02d}-{lower + 6:02d}", calendar_seconds=denominator,
                live_seconds=numerator,
                coverage_percentage=_percentage(numerator, denominator),
            ))
        weekday_calendar = Counter()
        weekday_live = Counter()
        cursor = start
        while cursor < end:
            boundary = min(end, cursor.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1))
            label = "WEEKEND" if cursor.weekday() >= 5 else "WEEKDAY"
            weekday_calendar[label] += int((boundary - cursor).total_seconds())
            weekday_live[label] += _intersection_seconds(cursor, boundary, live)
            cursor = boundary
        weekday = tuple(
            HourCoverage(
                label=label, calendar_seconds=weekday_calendar[label],
                live_seconds=weekday_live[label],
                coverage_percentage=_percentage(weekday_live[label], weekday_calendar[label]),
            )
            for label in ("WEEKDAY", "WEEKEND")
        )
        return hourly, tuple(groups), weekday

    @staticmethod
    def _quality(telemetry, live_pct, decision_pct, observed_hours):
        if not telemetry or live_pct is None or decision_pct is None:
            return CoverageQuality.INSUFFICIENT, "Durable runtime or decision coverage is insufficient."
        if live_pct < 25 or observed_hours < 8 or decision_pct < 90:
            return CoverageQuality.LIMITED, "Most calendar/UTC coverage or live decision coverage is still limited."
        if live_pct < 75 or observed_hours < 20 or decision_pct < 99:
            return CoverageQuality.MODERATE, "Coverage is useful but not broad across time and decision cycles."
        return CoverageQuality.BROAD, "Coverage is broad across calendar time, UTC hours, and live decision cycles."
