from __future__ import annotations

from monster.integrity.models import CoverageFormula


def percentage(numerator: int | float, denominator: int | float) -> float | None:
    return round(float(numerator) * 100.0 / float(denominator), 6) if denominator else None


def experiment_calendar_coverage(*, live_seconds: int, wall_seconds: int, window: str) -> CoverageFormula:
    return CoverageFormula(
        metric_name="LIVE_COVERAGE_EXPERIMENT_CALENDAR", numerator=live_seconds,
        denominator=wall_seconds, value_percent=percentage(live_seconds, wall_seconds),
        formula="runtime_live_seconds / runtime_wall_seconds * 100",
        numerator_meaning="seconds bracketed by forward RUNTIME_LIVE_STARTED/OFFLINE audit events",
        denominator_meaning="calendar seconds from experiment seal/start to report as_of",
        included_states=("RUNTIME_LIVE_STARTED",), excluded_states=("RUNTIME_OFFLINE_STARTED",),
        time_window=window, scope="sealed forward experiment",
        caveat="This does NOT mean exchange-history coverage.",
    )


def recorded_runtime_coverage(*, live_seconds: int, calendar_seconds: int, window: str) -> CoverageFormula:
    return CoverageFormula(
        metric_name="LIVE_COVERAGE_RECORDED_RUNTIME", numerator=live_seconds,
        denominator=calendar_seconds, value_percent=percentage(live_seconds, calendar_seconds),
        formula="LIVE runtime-transition seconds / experiment calendar seconds * 100",
        numerator_meaning="union of LIVE intervals reconstructed from runtime sessions/transitions",
        denominator_meaning="calendar seconds in selected operator coverage window",
        included_states=("LIVE",), excluded_states=("DEGRADED", "RECOVERING", "BACKFILLING", "CATCHING_UP", "OFFLINE"),
        time_window=window, scope="runtime session and transition ledger",
        caveat="This does NOT mean exchange-history coverage.",
    )


def decision_symbol_minute_coverage(*, observed: int, expected: int, window: str) -> CoverageFormula:
    return CoverageFormula(
        metric_name="DECISION_COVERAGE_LIVE_SYMBOL_MINUTES", numerator=observed,
        denominator=expected, value_percent=percentage(observed, expected),
        formula="observed live decision symbol-minutes / expected eligible live symbol-minutes * 100",
        numerator_meaning="distinct configured-symbol evaluations in eligible LIVE minute buckets",
        denominator_meaning="eligible LIVE minute buckets multiplied by configured symbol count",
        included_states=("LIVE", "configured symbols"), excluded_states=("offline minutes", "unconfigured symbols"),
        time_window=window, scope="decision evaluation coverage",
        caveat="This is not win rate, trade coverage, whole-exchange coverage, or total-crypto-market coverage.",
    )
