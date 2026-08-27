from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta

from monster.research_evidence.builder import STRATEGY_REQUIREMENT_PROFILES, profile_evaluable
from monster.research_evidence.models import EvidenceProvenance, SnapshotState


WINDOWS = {
    "1h": timedelta(hours=1), "6h": timedelta(hours=6),
    "24h": timedelta(hours=24), "7d": timedelta(days=7),
}
WINDOW_ALIASES = {
    "last_1h": "1h", "last_6h": "6h", "last_24h": "24h",
    "current": "current_session",
}
VALID_WINDOWS = frozenset({"all", "current_session", *WINDOWS, *WINDOW_ALIASES})


class InvalidCoverageWindow(ValueError):
    pass


def normalize_window(value: str) -> str:
    if value not in VALID_WINDOWS:
        raise InvalidCoverageWindow(
            f"unknown research coverage window {value!r}; expected one of "
            + ", ".join(sorted(VALID_WINDOWS))
        )
    return WINDOW_ALIASES.get(value, value)


def _longest_minutes(values: set[datetime]) -> int:
    longest = current = 0
    previous = None
    for value in sorted(values):
        current = current + 1 if previous is not None and value - previous == timedelta(minutes=1) else 1
        longest = max(longest, current)
        previous = value
    return longest


class ResearchCoverageService:
    """Coverage denominator is configured symbol-minutes while collector was live."""

    def __init__(self, repository, *, configured_symbols: int = 12) -> None:
        self.repository = repository
        self.configured_symbols = configured_symbols

    async def snapshot(self, *, now: datetime, window: str = "all") -> dict:
        current = now.astimezone(UTC)
        requested_window = window
        window = normalize_window(window)
        events = await self.repository.list_events()
        start = None if window in {"all", "current_session"} else current - WINDOWS[window]
        if window == "current_session":
            starts = [value.occurred_at for value in events if value.event_type == "STARTED"]
            start = max(starts, default=current)
        rows = await self.repository.coverage_records(start=start, end=current)
        live_minutes = self._live_minutes(events, rows, current, period_start=start)
        expected = len(live_minutes) * self.configured_symbols
        complete = [item for item in rows if item["state"] == SnapshotState.COMPLETE.value]
        partial = [item for item in rows if item["state"] == SnapshotState.PARTIAL.value]
        provenance = Counter(
            key for item in rows for key, count in item["provenance_breakdown"].items() if count
        )
        component = {
            name: sum(item["coverage_flags"].get(name, False) for item in rows)
            for name in sorted({key for item in rows for key in item["coverage_flags"]})
        }
        strategy = {
            profile: sum(all(item["coverage_flags"].get(required.value, False)
                             for required in requirements) for item in rows)
            for profile, requirements in STRATEGY_REQUIREMENT_PROFILES.items()
        }
        strategy_first = {
            profile: min((item["as_of"] for item in rows
                if all(item["coverage_flags"].get(required.value, False)
                       for required in requirements)), default=None)
            for profile, requirements in STRATEGY_REQUIREMENT_PROFILES.items()
        }
        strategy_missing = {
            profile: {
                required.value: sum(not item["coverage_flags"].get(required.value, False)
                                    for item in rows)
                for required in sorted(requirements, key=lambda item: item.value)
                if any(not item["coverage_flags"].get(required.value, False) for item in rows)
            }
            for profile, requirements in STRATEGY_REQUIREMENT_PROFILES.items()
        }
        complete_minutes = {minute for minute in live_minutes
            if sum(item["state"] == SnapshotState.COMPLETE.value and
                   item["as_of"].replace(second=0, microsecond=0) == minute for item in rows)
               == self.configured_symbols}
        missing = Counter(flag.split(":", 1)[1] for item in rows for flag in item["quality_flags"]
                          if flag.startswith("MISSING:"))
        first = min((item["as_of"] for item in complete), default=None)
        last = max((item["as_of"] for item in complete), default=None)
        return {
            "window": requested_window, "canonical_window": window,
            "collector_live_minutes": len(live_minutes),
            "expected_symbol_minutes": expected, "actual_snapshots": len(rows),
            "complete_snapshots": len(complete), "partial_snapshots": len(partial),
            "insufficient_snapshots": len(rows) - len(complete) - len(partial),
            "missing_snapshots": max(0, expected - len(rows)),
            "live_observed": sum(item["knowledge_mode"] == "LIVE_RESEARCH_EVIDENCE" for item in rows),
            "backfilled": provenance[EvidenceProvenance.BACKFILLED.value],
            "reconstructed": provenance[EvidenceProvenance.RECONSTRUCTED.value],
            "component_actual": component, "strategy_evaluable": strategy,
            "strategy_readiness": {
                profile: {
                    "evaluable_symbol_minutes": count,
                    "expected_symbol_minutes": expected,
                    "evaluable_percentage": count / expected * 100 if expected else 0.0,
                    "first_evaluable_timestamp": strategy_first[profile],
                    "missing_requirements": strategy_missing[profile],
                }
                for profile, count in strategy.items()
            },
            "fully_evaluable_symbol_minutes": len(complete),
            "joint_evaluable_percentage": (len(complete) / expected * 100 if expected else 0.0),
            "first_fully_evaluable_timestamp": first,
            "last_fully_evaluable_timestamp": last,
            "longest_continuous_fully_evaluable_window_minutes": _longest_minutes(complete_minutes),
            "missing_component_breakdown": dict(missing.most_common()),
            "denominator_explanation": (
                "Expected configured symbol-minute snapshots only while the research collector "
                "was LIVE; this is not coverage of complete exchange history."
            ),
        }

    @staticmethod
    def _live_minutes(events, rows, now, *, period_start=None):
        starts = sorted(item.occurred_at for item in events if item.event_type == "STARTED")
        stops = sorted(item.occurred_at for item in events if item.event_type in {"STOPPED", "ERROR"})
        result = set()
        latest_row = max((item["as_of"] for item in rows), default=None)
        for index, start in enumerate(starts):
            next_start = starts[index + 1] if index + 1 < len(starts) else None
            stop = next((value for value in stops if value >= start and
                         (next_start is None or value < next_start)), None)
            end = stop or next_start or (now if latest_row and now - latest_row <= timedelta(minutes=3)
                                         else latest_row or start)
            bounded_start = max(start, period_start) if period_start is not None else start
            bounded_end = min(end, now)
            if bounded_end < bounded_start:
                continue
            cursor = bounded_start.replace(second=0, microsecond=0)
            while cursor <= bounded_end.replace(second=0, microsecond=0):
                result.add(cursor); cursor += timedelta(minutes=1)
        return result
