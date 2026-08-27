import pytest

from monster.integrity.coverage import (
    decision_symbol_minute_coverage,
    experiment_calendar_coverage,
    percentage,
    recorded_runtime_coverage,
)
from monster.integrity.models import RuntimeOperationalState
from monster.integrity.runtime_health import summarize_runtime_health


def test_known_29_6_calendar_ratio():
    value = experiment_calendar_coverage(live_seconds=234464, wall_seconds=790957, window="experiment")
    assert value.value_percent == pytest.approx(29.643078)
    assert value.numerator == 234464 and value.denominator == 790957


def test_live_coverage_formula_and_caveat_explicit():
    value = recorded_runtime_coverage(live_seconds=137, calendar_seconds=1000, window="all")
    assert value.value_percent == 13.7
    assert value.metric_name == "LIVE_COVERAGE_RECORDED_RUNTIME"
    assert "does NOT mean exchange-history" in value.caveat


def test_decision_coverage_formula_explicit():
    value = decision_symbol_minute_coverage(observed=1080, expected=1200, window="24h")
    assert value.value_percent == 90
    assert "symbol-minutes" in value.formula
    assert "win rate" in value.caveat


@pytest.mark.parametrize("numerator,denominator,expected", [(1, 2, 50), (0, 2, 0), (2, 0, None), (3, 4, 75)])
def test_percentage_units(numerator, denominator, expected):
    assert percentage(numerator, denominator) == expected


def test_process_down_state():
    value = summarize_runtime_health(process_up=False, market_connected=False, market_fresh=False, analytics_fresh=False, decision_active=False, financial_ready=False)
    assert value.state is RuntimeOperationalState.PROCESS_DOWN


@pytest.mark.parametrize("connected,fresh", [(False, False), (True, False)])
def test_process_alive_market_blind(connected, fresh):
    value = summarize_runtime_health(process_up=True, market_connected=connected, market_fresh=fresh, analytics_fresh=True, decision_active=True, financial_ready=True)
    assert value.state is RuntimeOperationalState.PROCESS_ALIVE_MARKET_BLIND


def test_market_fresh_but_analytics_stale():
    value = summarize_runtime_health(process_up=True, market_connected=True, market_fresh=True, analytics_fresh=False, decision_active=True, financial_ready=True)
    assert value.state is RuntimeOperationalState.PROCESS_ALIVE_ANALYTICS_STALE


def test_financial_blocked_distinct_from_market_blind():
    value = summarize_runtime_health(process_up=True, market_connected=True, market_fresh=True, analytics_fresh=True, decision_active=True, financial_ready=False)
    assert value.state is RuntimeOperationalState.PROCESS_ALIVE_FINANCIAL_BLOCKED


def test_fully_operational():
    value = summarize_runtime_health(process_up=True, market_connected=True, market_fresh=True, analytics_fresh=True, decision_active=True, financial_ready=True)
    assert value.state is RuntimeOperationalState.OPERATIONAL
