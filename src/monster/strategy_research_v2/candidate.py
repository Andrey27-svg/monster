from __future__ import annotations

from monster.strategy_research_v2.models import (
    CandidateGate,
    CandidateVerdict,
    CoverageAwareMetrics,
    FinancialResearchMetrics,
    ScopeResult,
)


def evaluate_candidate_gate(
    *,
    gate: CandidateGate,
    coverage: CoverageAwareMetrics,
    metrics: FinancialResearchMetrics,
    by_symbol: dict[str, ScopeResult],
    by_block: dict[str, ScopeResult],
) -> tuple[CandidateVerdict, tuple[str, ...]]:
    failures: list[str] = []
    if metrics.trades < gate.minimum_trades:
        failures.append("MINIMUM_TRADES_NOT_MET")
    if coverage.coverage_ratio < gate.minimum_coverage:
        failures.append("MINIMUM_CONTEXT_COVERAGE_NOT_MET")
    if metrics.net_expectancy_after_costs_rub is None or metrics.net_expectancy_after_costs_rub <= gate.minimum_net_expectancy_rub:
        failures.append("NET_EXPECTANCY_NOT_POSITIVE")
    if metrics.profit_factor is None or metrics.profit_factor <= gate.minimum_profit_factor:
        failures.append("PROFIT_FACTOR_NOT_ABOVE_ONE")
    if metrics.return_pct <= gate.minimum_return_over_cash_pct:
        failures.append("RETURN_DOES_NOT_BEAT_CASH")
    if metrics.max_drawdown_pct > gate.maximum_drawdown_pct:
        failures.append("MAX_DRAWDOWN_TOO_HIGH")
    if metrics.cost_to_gross_profit_ratio is None or metrics.cost_to_gross_profit_ratio > gate.maximum_cost_to_gross_profit:
        failures.append("COSTS_DOMINATE_GROSS_PROFIT")
    profitable = sum(1 for item in by_symbol.values() if item.net_pnl_rub > 0)
    if profitable < gate.minimum_profitable_symbols:
        failures.append("INSUFFICIENT_PROFITABLE_SYMBOLS")
    if metrics.symbol_concentration is None or metrics.symbol_concentration > gate.maximum_symbol_concentration:
        failures.append("SYMBOL_CONCENTRATION_TOO_HIGH_OR_UNKNOWN")
    active_blocks = sum(1 for item in by_block.values() if item.trades > 0)
    if active_blocks < gate.minimum_active_chronological_blocks:
        failures.append("INSUFFICIENT_TIME_DISTRIBUTION")

    if not failures:
        return CandidateVerdict.SHADOW_CANDIDATE, ()
    core = {
        "MINIMUM_TRADES_NOT_MET",
        "MINIMUM_CONTEXT_COVERAGE_NOT_MET",
        "NET_EXPECTANCY_NOT_POSITIVE",
        "PROFIT_FACTOR_NOT_ABOVE_ONE",
        "RETURN_DOES_NOT_BEAT_CASH",
    }
    if core.intersection(failures):
        return CandidateVerdict.REJECT, tuple(failures)
    if len(failures) <= 2:
        return CandidateVerdict.PROMISING, tuple(failures)
    return CandidateVerdict.WEAK, tuple(failures)
