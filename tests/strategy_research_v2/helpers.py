from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from monster.common.fingerprint import fingerprint
from monster.derivatives.models import BasisState, DerivativesMarketState, FundingState, OIState
from monster.market.models import Symbol
from monster.market_context.models import (
    AlignmentState,
    LeadershipState,
    MomentumState,
    RelativeStrengthState,
    StablecoinState,
    TrendState,
    VolatilityState,
)
from monster.strategy_research_v2.models import (
    CoverageAwareMetrics,
    DerivativesResearchContext,
    FinancialResearchMetrics,
    HistoricalOverlapAudit,
    MarketResearchContext,
    ScopeResult,
    SourceCoverage,
    StrategyEvidence,
)


NOW = datetime(2026, 8, 18, 8, 0, tzinfo=UTC)


def derivatives(**changes) -> DerivativesResearchContext:
    values = dict(
        as_of=NOW,
        funding_state=FundingState.NEUTRAL,
        funding_rate=Decimal("0.00001"),
        funding_observed_at=NOW,
        oi_state=OIState.RISING,
        oi_change_15m=Decimal("0.01"),
        oi_change_60m=Decimal("0.02"),
        oi_observed_at=NOW,
        basis_state=BasisState.NEUTRAL,
        basis_pct=Decimal("0.001"),
        basis_observed_at=NOW,
        market_state=DerivativesMarketState.LEVERAGE_BUILDUP,
        provenance=("LIVE_OBSERVED",),
        evidence_fingerprints=("d" * 64,),
    )
    values.update(changes)
    return DerivativesResearchContext(**values)


def market(**changes) -> MarketResearchContext:
    values = dict(
        as_of=NOW,
        timeframe_observed_at=NOW,
        breadth_observed_at=NOW,
        relative_strength_observed_at=NOW,
        stablecoin_observed_at=NOW,
        return_5m=Decimal("0.001"),
        return_15m=Decimal("0.002"),
        return_1h=Decimal("0.004"),
        trend_5m=TrendState.UP,
        trend_15m=TrendState.UP,
        trend_1h=TrendState.UP,
        trend_4h=TrendState.UP,
        trend_1d=TrendState.UP,
        momentum_15m=MomentumState.POSITIVE,
        volatility_15m=VolatilityState.NORMAL,
        volatility_1h=VolatilityState.NORMAL,
        alignment=AlignmentState.BULL_LEAN,
        breadth_positive_1h=Decimal("0.75"),
        breadth_positive_4h=Decimal("0.75"),
        equal_weight_return_1h=Decimal("0.002"),
        leadership=LeadershipState.BROAD_PARTICIPATION,
        relative_strength_state=RelativeStrengthState.STRONG,
        relative_to_btc_1h=Decimal("0.004"),
        relative_to_eth_1h=Decimal("0.004"),
        relative_to_market_1h=Decimal("0.004"),
        usdt_state=StablecoinState.PEGGED,
        usdc_state=StablecoinState.PEGGED,
        four_hour_complete=True,
        one_day_complete=True,
        provenance=("LIVE_OBSERVED",),
        evidence_fingerprints=("m" * 64,),
    )
    values.update(changes)
    return MarketResearchContext(**values)


def evidence(*, derivative=None, market_context=None, baseline=True, as_of=NOW) -> StrategyEvidence:
    return StrategyEvidence(
        symbol=Symbol.SOL_USDT,
        as_of=as_of,
        derivatives=derivatives() if derivative is None else derivative,
        market=market() if market_context is None else market_context,
        baseline_entry_eligible=baseline,
    )


def audit() -> HistoricalOverlapAudit:
    source = SourceCoverage(
        data_type="fixture",
        available_start=NOW,
        available_end=NOW,
        observation_count=1,
        symbols=12,
        provenance=("LIVE_OBSERVED",),
        historical_series=False,
        quality="SINGLE_SNAPSHOT",
    )
    values = dict(
        version="strategy-research-v2-overlap-audit-v1",
        audited_at=NOW,
        configured_start=NOW,
        configured_end=NOW.replace(hour=9),
        sources=(source,),
        joint_start=None,
        joint_end=None,
        joint_evaluable_minutes=0,
        financial_primary_run_allowed=False,
        reason_codes=("NO_OVERLAP",),
        dataset_fingerprint="a" * 64,
    )
    return HistoricalOverlapAudit(fingerprint=fingerprint(values), **values)


def passing_gate_inputs():
    coverage = CoverageAwareMetrics(
        configured_start=NOW,
        configured_end=NOW.replace(hour=9),
        total_market_minutes=60,
        eligible_context_minutes=54,
        ineligible_minutes_missing_data=6,
        coverage_ratio=Decimal("0.9"),
        valid_decision_opportunities=100,
        insufficient_data_blocks=6,
        denominator="fixture minutes",
    )
    metrics = FinancialResearchMetrics(
        trades=40,
        initial_capital_rub=Decimal("1000"),
        ending_capital_rub=Decimal("1050"),
        net_pnl_rub=Decimal("50"),
        return_pct=Decimal("0.05"),
        win_rate=Decimal("0.55"),
        gross_profit_rub=Decimal("100"),
        gross_loss_rub=Decimal("50"),
        fees_rub=Decimal("5"),
        spread_slippage_rub=Decimal("5"),
        turnover_rub=Decimal("5000"),
        profit_factor=Decimal("2"),
        average_win_rub=Decimal("5"),
        average_loss_rub=Decimal("-3"),
        gross_expectancy_rub=Decimal("1.5"),
        net_expectancy_after_costs_rub=Decimal("1.25"),
        max_drawdown_rub=Decimal("50"),
        max_drawdown_pct=Decimal("0.05"),
        exposure_ratio=Decimal("0.2"),
        average_holding_minutes=Decimal("30"),
        median_holding_minutes=Decimal("25"),
        trades_per_day=Decimal("2"),
        rejected_entries=10,
        return_per_drawdown=Decimal("1"),
        cost_to_gross_profit_ratio=Decimal("0.1"),
        profitable_symbols=3,
        symbol_concentration=Decimal("0.4"),
    )
    scope = {
        name: ScopeResult(
            trades=10,
            net_pnl_rub=Decimal("10"),
            expectancy_rub=Decimal("1"),
            max_drawdown_rub=Decimal("5"),
            context_coverage=Decimal("0.9"),
        )
        for name in ("BTC/USDT", "ETH/USDT", "SOL/USDT")
    }
    blocks = {
        name: ScopeResult(
            trades=10,
            net_pnl_rub=Decimal("10"),
            expectancy_rub=Decimal("1"),
            max_drawdown_rub=Decimal("5"),
            context_coverage=Decimal("0.9"),
        )
        for name in ("FIRST", "MIDDLE", "LAST")
    }
    return coverage, metrics, scope, blocks
