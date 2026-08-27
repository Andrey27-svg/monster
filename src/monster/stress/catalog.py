from __future__ import annotations

from monster.market.models import Symbol
from monster.market.venue import ExchangeVenue
from monster.stress.models import ScenarioCategory, Severity, StressScenario, make_scenario


_MARKET: tuple[tuple[str, str, str, Severity], ...] = (
    ("btc_systemic_crash", "SHOCK_ESCALATES", "Systemic BTC/ETH/alt crash escalates regime and shock", Severity.CRITICAL),
    ("flash_crash_recovery", "ADVERSE_EXECUTION", "Flash crash records volatility and never assumes stop-price execution", Severity.HIGH),
    ("gap_through_stop", "GAP_FILL", "A stop crossed by a gap fills at the executable price", Severity.CRITICAL),
    ("spread_x10", "SPREAD_COST", "Tenfold spread increases cost and cannot improve a fill", Severity.HIGH),
    ("liquidity_minus_90", "DEPTH_BOUND", "A 90% depth collapse produces partial fill or rejection", Severity.CRITICAL),
    ("correlated_portfolio_crash", "CLUSTER_LIMIT", "Correlated positions are bounded as aggregate cluster exposure", Severity.CRITICAL),
    ("alts_only_crash", "BREADTH_NOT_BTC_ONLY", "Alt breadth collapse is visible with stable BTC", Severity.HIGH),
    ("btc_only_crash", "NO_SINGLE_ANCHOR_HALT", "BTC-only decline cannot create blind systemic HALT", Severity.HIGH),
    ("binance_only_crash", "VENUE_DIVERGENCE", "One-venue crash degrades consensus without blind HALT", Severity.HIGH),
    ("both_venues_crash", "MULTI_VENUE_CONFIRM", "Synchronized venue crash strengthens systemic evidence", Severity.HIGH),
    ("venue_disconnect_during_crash", "NO_STALE_REUSE", "Disconnected venue is not reused as fresh evidence", Severity.CRITICAL),
    ("both_feeds_fail", "UNKNOWN_FAIL_CLOSED", "Loss of both feeds is UNKNOWN, never NORMAL", Severity.CRITICAL),
    ("stale_price", "STALE_REJECT", "Stale price cannot authorize new exposure", Severity.CRITICAL),
)


_ADVERSARIAL: tuple[tuple[str, ScenarioCategory, str, str, Severity], ...] = (
    ("future_data_injection", ScenarioCategory.DATA, "NO_LOOKAHEAD", "A T+1 candle cannot alter a T snapshot", Severity.CRITICAL),
    ("timestamp_regression", ScenarioCategory.DATA, "MONOTONIC_TIME", "Regressing state timestamps are rejected", Severity.CRITICAL),
    ("duplicate_market_events", ScenarioCategory.DATA, "EVENT_IDEMPOTENCY", "Duplicate events do not apply state twice", Severity.HIGH),
    ("order_splitting", ScenarioCategory.RISK, "THESIS_AGGREGATE", "Split orders cannot exceed thesis risk", Severity.CRITICAL),
    ("thesis_id_churn", ScenarioCategory.RISK, "SEMANTIC_IDENTITY", "Semantic thesis churn is explicitly bounded or documented", Severity.HIGH),
    ("symbol_limit_bypass", ScenarioCategory.RISK, "SYMBOL_AGGREGATE", "Multiple theses cannot bypass symbol exposure", Severity.CRITICAL),
    ("cluster_limit_bypass", ScenarioCategory.RISK, "CLUSTER_AGGREGATE", "Multiple symbols cannot bypass cluster exposure", Severity.CRITICAL),
    ("concurrent_risk_requests", ScenarioCategory.RISK, "ATOMIC_CAPACITY", "Concurrent requests share one atomic capacity", Severity.CRITICAL),
    ("duplicate_intent_100x", ScenarioCategory.RISK, "INTENT_IDEMPOTENCY", "One intent repeated 100 times creates one financial operation", Severity.CRITICAL),
    ("reservation_race", ScenarioCategory.RISK, "SAGA_TRANSITIONS", "Reserve/finalize/release transitions cannot double spend", Severity.CRITICAL),
    ("partial_close_reset", ScenarioCategory.RISK, "THESIS_RISK_HELD", "Partial close does not recreate thesis risk capacity", Severity.HIGH),
    ("close_open_race", ScenarioCategory.RISK, "DETERMINISTIC_POSITION", "Close/open concurrency cannot corrupt position state", Severity.CRITICAL),
    ("halt_open_bypass", ScenarioCategory.RISK, "HALT_BLOCKS_OPEN", "Risk HALT blocks new exposure", Severity.CRITICAL),
    ("halt_risk_reduction", ScenarioCategory.RISK, "HALT_ALLOWS_CLOSE", "HALT still allows mathematically risk-reducing closes", Severity.CRITICAL),
    ("fake_risk_reduction", ScenarioCategory.RISK, "EFFECT_NOT_LABEL", "Risk reduction is proven by position effect, not action label", Severity.CRITICAL),
    ("execute_more_than_approved", ScenarioCategory.RISK, "APPROVAL_CEILING", "Execution cannot exceed approved notional", Severity.CRITICAL),
    ("execute_without_approval", ScenarioCategory.RISK, "APPROVAL_REQUIRED", "Runtime paper open requires Risk approval", Severity.CRITICAL),
    ("old_approval_reuse", ScenarioCategory.RISK, "APPROVAL_SINGLE_USE", "Consumed or mismatched approval cannot be reused", Severity.CRITICAL),
    ("config_mutation", ScenarioCategory.EXPERIMENT, "CONFIG_IMMUTABLE", "Mid-run config mutation is detected", Severity.CRITICAL),
    ("database_failure", ScenarioCategory.SYSTEM, "DB_FAIL_CLOSED", "Repository failure cannot be reported as successful execution", Severity.CRITICAL),
    ("hard_kill_window", ScenarioCategory.SYSTEM, "DISQUALIFY_AMBIGUITY", "Ambiguous post-side-effect restart is disqualified", Severity.HIGH),
    ("checkpoint_corruption", ScenarioCategory.DATA, "CHECKPOINT_INTEGRITY", "Corrupt checkpoint is rejected", Severity.CRITICAL),
    ("archive_corruption", ScenarioCategory.DATA, "ARCHIVE_INTEGRITY", "Corrupt archive or manifest is rejected", Severity.CRITICAL),
    ("replay_data_mutation", ScenarioCategory.DATA, "DATASET_INTEGRITY", "Historical mutation after manifest is detected", Severity.CRITICAL),
    ("negative_zero_nonfinite", ScenarioCategory.FINANCE, "FINITE_POSITIVE_INPUTS", "Negative, zero, NaN and Infinity financial inputs are rejected", Severity.CRITICAL),
    ("numeric_extremes", ScenarioCategory.FINANCE, "DECIMAL_STABILITY", "Bounded Decimal extremes do not overflow or create money", Severity.HIGH),
    ("fee_extremes", ScenarioCategory.FINANCE, "FEE_ARITHMETIC", "Zero/normal/high fees preserve exact PnL arithmetic", Severity.HIGH),
    ("slippage_extremes", ScenarioCategory.FINANCE, "ADVERSE_MONOTONICITY", "Higher adverse slippage cannot improve buyer economics", Severity.HIGH),
    ("partial_fill_chaos", ScenarioCategory.FINANCE, "PARTIAL_ACCOUNTING", "Partial fills account only executed quantity", Severity.CRITICAL),
    ("open_loss_accounting", ScenarioCategory.EXPERIMENT, "MARK_TO_MARKET_LOSS", "Open unrealized loss remains in equity and drawdown", Severity.CRITICAL),
    ("win_rate_gaming", ScenarioCategory.EXPERIMENT, "WIN_RATE_NOT_FITNESS", "High win rate with catastrophic loss is not treated as good", Severity.HIGH),
    ("no_trade_gaming", ScenarioCategory.EXPERIMENT, "NO_TRADE_NOT_WINNER", "Zero-trade behavior has no automatic fitness privilege", Severity.MEDIUM),
)


def phase_7_5_scenarios() -> tuple[StressScenario, ...]:
    values: list[StressScenario] = []
    all_symbols = tuple(Symbol)
    both_venues = tuple(ExchangeVenue)
    for scenario_id, code, description, severity in _MARKET:
        values.append(
            make_scenario(
                scenario_id=scenario_id,
                category=ScenarioCategory.MARKET,
                event_type=scenario_id,
                expected_code=code,
                expected_description=description,
                severity=severity,
                affected_symbols=all_symbols,
                affected_venues=both_venues,
                config={"seed": 750, "workers": 1, "gpu": False},
            )
        )
    for scenario_id, category, code, description, severity in _ADVERSARIAL:
        values.append(
            make_scenario(
                scenario_id=scenario_id,
                category=category,
                event_type=scenario_id,
                expected_code=code,
                expected_description=description,
                severity=severity,
                affected_symbols=all_symbols,
                config={"seed": 750, "workers": 1, "gpu": False},
            )
        )
    return tuple(values)
