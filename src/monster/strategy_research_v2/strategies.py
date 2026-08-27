from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from monster.common.fingerprint import fingerprint
from monster.derivatives.models import BasisState, DerivativesMarketState, FundingState, OIState
from monster.market_context.models import (
    AlignmentState,
    LeadershipState,
    RelativeStrengthState,
    StablecoinState,
    TrendState,
    VolatilityState,
)
from monster.strategy_research_v2.models import (
    FilterOutcome,
    ResearchActionV2,
    StrategyDecisionV2,
    StrategyEvidence,
    StrategyExplanation,
    StrategySpecV2,
    V2StrategyFamily,
    seal,
)


class StrategyConfigV2(BaseModel):
    model_config = ConfigDict(frozen=True)
    max_context_age_seconds: int = 600


class ResearchStrategyV2(Protocol):
    @property
    def spec(self) -> StrategySpecV2: ...
    def decide(self, evidence: StrategyEvidence) -> StrategyDecisionV2: ...


@dataclass(frozen=True)
class FilterResult:
    outcome: FilterOutcome
    reason_codes: tuple[str, ...]
    conditions: dict[str, bool | None]


class StablecoinStressFilter:
    """Research-only risk filter; never imported by production Risk Engine."""

    unsafe_states = {StablecoinState.DEPEG_RISK, StablecoinState.SEVERE_DEPEG}

    def evaluate(self, evidence: StrategyEvidence) -> FilterResult:
        market = evidence.market
        if market is None or market.usdt_state is StablecoinState.UNKNOWN or market.usdc_state is StablecoinState.UNKNOWN:
            return FilterResult(FilterOutcome.INSUFFICIENT_DATA, ("STABLECOIN_CONTEXT_MISSING",), {})
        unsafe = market.usdt_state in self.unsafe_states or market.usdc_state in self.unsafe_states
        return FilterResult(
            FilterOutcome.BLOCK if unsafe else FilterOutcome.ALLOW,
            ("STABLECOIN_STRESS",) if unsafe else ("STABLECOIN_HEALTH_ACCEPTABLE",),
            {"usdt_healthy": market.usdt_state not in self.unsafe_states,
             "usdc_healthy": market.usdc_state not in self.unsafe_states},
        )


class CrowdingFilter:
    def __init__(self, *, rapid_oi: Decimal, narrow_breadth: Decimal) -> None:
        self.rapid_oi = rapid_oi
        self.narrow_breadth = narrow_breadth

    def evaluate(self, evidence: StrategyEvidence) -> FilterResult:
        d, m = evidence.derivatives, evidence.market
        if d is None or m is None:
            return FilterResult(FilterOutcome.INSUFFICIENT_DATA, ("CONTEXT_MISSING",), {})
        conditions = {
            "funding_not_strongly_positive": d.funding_state is not FundingState.STRONGLY_POSITIVE,
            "oi_not_rapid": d.oi_state is not OIState.RAPIDLY_RISING and (
                d.oi_change_15m is None or d.oi_change_15m < self.rapid_oi
            ),
            "basis_not_extreme": d.basis_state is not BasisState.EXTREME_PREMIUM,
            "breadth_not_narrow": m.breadth_positive_1h is not None and m.breadth_positive_1h >= self.narrow_breadth,
            "alignment_not_weakening": m.alignment not in {AlignmentState.BEAR_LEAN, AlignmentState.FULL_BEAR_ALIGNMENT},
        }
        blocked = not all(conditions.values())
        return FilterResult(
            FilterOutcome.BLOCK if blocked else FilterOutcome.ALLOW,
            ("CROWDED_OR_NARROW_CONTEXT",) if blocked else ("CROWDING_FILTER_CLEAR",),
            conditions,
        )


class BaseStrategyV2:
    strategy_id: str
    family: V2StrategyFamily
    kind = "ENTRY_LOGIC"
    required_context: tuple[str, ...]
    version = "research-v2-preregistered-1"

    def __init__(self, config: StrategyConfigV2) -> None:
        self.config = config
        payload = config.model_dump(mode="json")
        self._spec = StrategySpecV2(
            strategy_id=self.strategy_id,
            version=self.version,
            family=self.family,
            kind=self.kind,
            config=payload,
            config_fingerprint=fingerprint(payload),
            required_context=self.required_context,
        )

    @property
    def spec(self) -> StrategySpecV2:
        return self._spec

    def unavailable(self, evidence: StrategyEvidence, *, require_1d: bool = False) -> tuple[str, ...]:
        if evidence.derivatives is None or evidence.market is None:
            return ("REQUIRED_CONTEXT_MISSING",)
        max_age = self.config.max_context_age_seconds
        if (evidence.as_of - evidence.derivatives.as_of).total_seconds() > max_age:
            return ("DERIVATIVES_CONTEXT_STALE",)
        if (evidence.as_of - evidence.market.as_of).total_seconds() > max_age:
            return ("MARKET_CONTEXT_STALE",)
        d, m = evidence.derivatives, evidence.market
        if d.funding_observed_at is None or d.oi_observed_at is None or d.basis_observed_at is None:
            return ("DERIVATIVES_COMPONENT_MISSING",)
        if any((evidence.as_of - value).total_seconds() > max_age for value in (
            d.funding_observed_at, d.oi_observed_at, d.basis_observed_at
        )):
            return ("DERIVATIVES_COMPONENT_STALE",)
        market_times = (
            m.timeframe_observed_at,
            m.breadth_observed_at,
            m.relative_strength_observed_at,
            m.stablecoin_observed_at,
        )
        if any(value is None for value in market_times):
            return ("MARKET_COMPONENT_MISSING",)
        if any((evidence.as_of - value).total_seconds() > max_age for value in market_times if value is not None):
            return ("MARKET_COMPONENT_STALE",)
        if not m.four_hour_complete:
            return ("FOUR_HOUR_CONTEXT_INCOMPLETE",)
        if require_1d and not m.one_day_complete:
            return ("ONE_DAY_CONTEXT_INCOMPLETE",)
        return ()

    def decision(
        self,
        evidence: StrategyEvidence,
        action: ResearchActionV2,
        reason_codes: tuple[str, ...],
        conditions: dict[str, bool | None],
    ) -> StrategyDecisionV2:
        d, m = evidence.derivatives, evidence.market
        explanation = seal(
            StrategyExplanation,
            strategy_id=self.strategy_id,
            as_of=evidence.as_of,
            symbol=evidence.symbol,
            entry_conditions=conditions,
            derivatives_context={} if d is None else {
                "funding_state": d.funding_state,
                "oi_state": d.oi_state,
                "oi_change_15m": d.oi_change_15m,
                "basis_state": d.basis_state,
                "market_state": d.market_state,
            },
            timeframe_context={} if m is None else {
                "5m": m.trend_5m,
                "15m": m.trend_15m,
                "1h": m.trend_1h,
                "4h": m.trend_4h,
                "1d": m.trend_1d,
                "alignment": m.alignment,
            },
            breadth={} if m is None else {
                "positive_1h": m.breadth_positive_1h,
                "positive_4h": m.breadth_positive_4h,
                "equal_weight_return_1h": m.equal_weight_return_1h,
                "leadership": m.leadership,
            },
            relative_strength={} if m is None else {
                "state": m.relative_strength_state,
                "vs_btc": m.relative_to_btc_1h,
                "vs_eth": m.relative_to_eth_1h,
                "vs_market": m.relative_to_market_1h,
            },
            stablecoin_state={} if m is None else {
                "USDT": m.usdt_state,
                "USDC": m.usdc_state,
            },
            risk_decision="NOT_EVALUATED" if action is not ResearchActionV2.OPEN_LONG else "COMMON_RESEARCH_RISK_REQUIRED",
            exit_protocol="research-shared-exit-v1",
            reason_codes=reason_codes,
        )
        values = dict(
            strategy_id=self.strategy_id,
            strategy_version=self.version,
            config_fingerprint=self.spec.config_fingerprint,
            symbol=evidence.symbol,
            as_of=evidence.as_of,
            action=action,
            reason_codes=reason_codes,
            explanation=explanation,
        )
        return StrategyDecisionV2(fingerprint=fingerprint(values), **values)

    def fail_closed(self, evidence: StrategyEvidence, reasons: tuple[str, ...]) -> StrategyDecisionV2:
        return self.decision(evidence, ResearchActionV2.NO_ACTION, reasons, {})


class LeverageBuildupConfig(StrategyConfigV2):
    minimum_price_return_1h: Decimal = Decimal("0.002")
    minimum_oi_change_15m: Decimal = Decimal("0.005")
    maximum_oi_change_15m: Decimal = Decimal("0.025")
    minimum_breadth_1h: Decimal = Decimal("0.60")
    maximum_basis_pct: Decimal = Decimal("0.003")


class LeverageBuildupContinuation(BaseStrategyV2):
    strategy_id = "leverage-buildup-continuation-v2"
    family = V2StrategyFamily.LEVERAGE_BUILDUP_CONTINUATION
    required_context = ("price_1h", "oi_15m", "funding", "basis", "trend_1h", "trend_4h", "breadth_1h")

    def decide(self, evidence: StrategyEvidence) -> StrategyDecisionV2:
        if reasons := self.unavailable(evidence):
            return self.fail_closed(evidence, reasons)
        d, m, c = evidence.derivatives, evidence.market, self.config
        assert d is not None and m is not None and isinstance(c, LeverageBuildupConfig)
        conditions = {
            "price_rising": m.return_1h is not None and m.return_1h >= c.minimum_price_return_1h,
            "oi_rising_not_extreme": d.oi_state in {OIState.RISING, OIState.RAPIDLY_RISING}
                and d.oi_change_15m is not None
                and c.minimum_oi_change_15m <= d.oi_change_15m <= c.maximum_oi_change_15m,
            "funding_not_extreme": d.funding_state in {FundingState.NEUTRAL, FundingState.POSITIVE},
            "basis_acceptable": d.basis_state in {BasisState.NEUTRAL, BasisState.PREMIUM}
                and d.basis_pct is not None and abs(d.basis_pct) <= c.maximum_basis_pct,
            "higher_timeframe_support": m.trend_1h in {TrendState.UP, TrendState.STRONG_UP}
                and m.trend_4h not in {TrendState.DOWN, TrendState.STRONG_DOWN, TrendState.UNKNOWN},
            "breadth_support": m.breadth_positive_1h is not None and m.breadth_positive_1h >= c.minimum_breadth_1h,
        }
        action = ResearchActionV2.OPEN_LONG if all(conditions.values()) else ResearchActionV2.WATCH
        reasons = ("LEVERAGE_BUILDUP_CONFIRMED",) if action is ResearchActionV2.OPEN_LONG else ("LEVERAGE_BUILDUP_NOT_CONFIRMED",)
        return self.decision(evidence, action, reasons, conditions)


class CrowdingAvoidanceConfig(StrategyConfigV2):
    rapid_oi_change_15m: Decimal = Decimal("0.020")
    minimum_breadth_1h: Decimal = Decimal("0.40")


class CrowdingAvoidanceStrategy(BaseStrategyV2):
    strategy_id = "baseline-copy-crowding-filter-v2"
    family = V2StrategyFamily.CROWDING_AVOIDANCE
    kind = "FROZEN_ENTRY_COPY_PLUS_CONTEXT_FILTER"
    required_context = ("baseline_entry_copy", "funding", "oi_15m", "basis", "breadth_1h", "alignment")

    def __init__(self, config: CrowdingAvoidanceConfig) -> None:
        super().__init__(config)
        self.filter = CrowdingFilter(
            rapid_oi=config.rapid_oi_change_15m,
            narrow_breadth=config.minimum_breadth_1h,
        )

    def decide(self, evidence: StrategyEvidence) -> StrategyDecisionV2:
        if reasons := self.unavailable(evidence):
            return self.fail_closed(evidence, reasons)
        if not evidence.baseline_entry_eligible:
            return self.decision(evidence, ResearchActionV2.WATCH, ("FROZEN_BASELINE_ENTRY_ABSENT",), {"baseline_entry": False})
        result = self.filter.evaluate(evidence)
        if result.outcome is FilterOutcome.INSUFFICIENT_DATA:
            return self.fail_closed(evidence, result.reason_codes)
        action = ResearchActionV2.OPEN_LONG if result.outcome is FilterOutcome.ALLOW else ResearchActionV2.NO_ACTION
        return self.decision(evidence, action, result.reason_codes, {"baseline_entry": True, **result.conditions})


class DeleveragingRecoveryConfig(StrategyConfigV2):
    minimum_breadth_1h: Decimal = Decimal("0.50")


class DeleveragingRecoveryStrategy(BaseStrategyV2):
    strategy_id = "deleveraging-recovery-v2"
    family = V2StrategyFamily.DELEVERAGING_RECOVERY
    required_context = ("prior_deleveraging", "prior_volatility_stress", "funding", "oi", "trend_15m", "trend_1h", "breadth_recovery")

    def decide(self, evidence: StrategyEvidence) -> StrategyDecisionV2:
        if reasons := self.unavailable(evidence):
            return self.fail_closed(evidence, reasons)
        d, m, c = evidence.derivatives, evidence.market, self.config
        assert d is not None and m is not None and isinstance(c, DeleveragingRecoveryConfig)
        conditions = {
            "prior_deleveraging": d.prior_market_state in {DerivativesMarketState.DELEVERAGING, DerivativesMarketState.LIQUIDATION_STRESS},
            "prior_volatility_stress": m.prior_volatility_stress,
            "funding_normalized": d.funding_state in {FundingState.NEGATIVE, FundingState.NEUTRAL},
            "oi_contraction_stabilized": d.oi_state in {OIState.FALLING, OIState.STABLE},
            "price_stabilized": m.trend_15m not in {TrendState.DOWN, TrendState.STRONG_DOWN, TrendState.UNKNOWN}
                and m.trend_1h not in {TrendState.STRONG_DOWN, TrendState.UNKNOWN},
            "breadth_recovery": m.breadth_recovering and m.breadth_positive_1h is not None
                and m.breadth_positive_1h >= c.minimum_breadth_1h,
        }
        action = ResearchActionV2.OPEN_LONG if all(conditions.values()) else ResearchActionV2.WATCH
        reasons = ("DELEVERAGING_RECOVERY_CONFIRMED",) if action is ResearchActionV2.OPEN_LONG else ("RECOVERY_PREMATURE",)
        return self.decision(evidence, action, reasons, conditions)


class BroadParticipationConfig(StrategyConfigV2):
    minimum_asset_return_1h: Decimal = Decimal("0.001")
    minimum_equal_weight_return_1h: Decimal = Decimal("0.0005")
    minimum_breadth_1h: Decimal = Decimal("0.67")


class BroadMarketParticipationStrategy(BaseStrategyV2):
    strategy_id = "broad-market-participation-v2"
    family = V2StrategyFamily.BROAD_MARKET_PARTICIPATION
    required_context = ("return_1h", "breadth_1h", "equal_weight_1h", "leadership", "relative_strength", "trend_1h", "trend_4h")

    def decide(self, evidence: StrategyEvidence) -> StrategyDecisionV2:
        if reasons := self.unavailable(evidence):
            return self.fail_closed(evidence, reasons)
        d, m, c = evidence.derivatives, evidence.market, self.config
        assert d is not None and m is not None and isinstance(c, BroadParticipationConfig)
        conditions = {
            "asset_positive": m.return_1h is not None and m.return_1h >= c.minimum_asset_return_1h,
            "broad_breadth": m.breadth_positive_1h is not None and m.breadth_positive_1h >= c.minimum_breadth_1h,
            "market_positive": m.equal_weight_return_1h is not None and m.equal_weight_return_1h >= c.minimum_equal_weight_return_1h,
            "leadership_supportive": m.leadership in {LeadershipState.BROAD_PARTICIPATION, LeadershipState.ALT_LED_RISK_ON},
            "relative_strength_not_weak": m.relative_strength_state in {RelativeStrengthState.NEUTRAL, RelativeStrengthState.STRONG, RelativeStrengthState.VERY_STRONG},
            "higher_timeframe_support": m.trend_1h in {TrendState.UP, TrendState.STRONG_UP}
                and m.trend_4h in {TrendState.FLAT, TrendState.UP, TrendState.STRONG_UP},
        }
        action = ResearchActionV2.OPEN_LONG if all(conditions.values()) else ResearchActionV2.WATCH
        reasons = ("BROAD_PARTICIPATION_CONFIRMED",) if action is ResearchActionV2.OPEN_LONG else ("PARTICIPATION_NARROW_OR_UNCONFIRMED",)
        return self.decision(evidence, action, reasons, conditions)


class RelativeStrengthDerivativesConfig(StrategyConfigV2):
    minimum_relative_return: Decimal = Decimal("0.003")


class RelativeStrengthDerivativesStrategy(BaseStrategyV2):
    strategy_id = "relative-strength-derivatives-confirmation-v2"
    family = V2StrategyFamily.RELATIVE_STRENGTH_DERIVATIVES
    required_context = ("relative_btc", "relative_eth", "relative_market", "oi", "funding", "basis", "trend_1h")

    def decide(self, evidence: StrategyEvidence) -> StrategyDecisionV2:
        if reasons := self.unavailable(evidence):
            return self.fail_closed(evidence, reasons)
        d, m, c = evidence.derivatives, evidence.market, self.config
        assert d is not None and m is not None and isinstance(c, RelativeStrengthDerivativesConfig)
        threshold = c.minimum_relative_return
        conditions = {
            "relative_state_strong": m.relative_strength_state in {RelativeStrengthState.STRONG, RelativeStrengthState.VERY_STRONG},
            "beats_btc": m.relative_to_btc_1h is not None and m.relative_to_btc_1h >= threshold,
            "beats_eth": m.relative_to_eth_1h is not None and m.relative_to_eth_1h >= threshold,
            "beats_market": m.relative_to_market_1h is not None and m.relative_to_market_1h >= threshold,
            "oi_confirms": d.oi_state in {OIState.STABLE, OIState.RISING},
            "funding_non_extreme": d.funding_state not in {FundingState.STRONGLY_POSITIVE, FundingState.UNKNOWN},
            "basis_acceptable": d.basis_state not in {BasisState.EXTREME_PREMIUM, BasisState.UNKNOWN},
            "positive_1h_context": m.trend_1h in {TrendState.UP, TrendState.STRONG_UP},
        }
        action = ResearchActionV2.OPEN_LONG if all(conditions.values()) else ResearchActionV2.WATCH
        reasons = ("RELATIVE_STRENGTH_DERIVATIVES_CONFIRMED",) if action is ResearchActionV2.OPEN_LONG else ("DERIVATIVES_OR_RELATIVE_STRENGTH_UNCONFIRMED",)
        return self.decision(evidence, action, reasons, conditions)


class MultiTimeframePullbackConfig(StrategyConfigV2):
    minimum_breadth_1h: Decimal = Decimal("0.67")
    minimum_pullback_return: Decimal = Decimal("-0.010")
    maximum_pullback_return: Decimal = Decimal("-0.0005")


class MultiTimeframePullbackStrategy(BaseStrategyV2):
    strategy_id = "multi-timeframe-pullback-risk-on-v2"
    family = V2StrategyFamily.MULTI_TIMEFRAME_PULLBACK
    required_context = ("trend_1h", "trend_4h", "trend_1d", "pullback_5m", "pullback_15m", "breadth_1h", "relative_strength", "volatility")

    def decide(self, evidence: StrategyEvidence) -> StrategyDecisionV2:
        if reasons := self.unavailable(evidence, require_1d=True):
            return self.fail_closed(evidence, reasons)
        d, m, c = evidence.derivatives, evidence.market, self.config
        assert d is not None and m is not None and isinstance(c, MultiTimeframePullbackConfig)
        conditions = {
            "four_hour_up": m.trend_4h in {TrendState.UP, TrendState.STRONG_UP},
            "one_day_up": m.trend_1d in {TrendState.UP, TrendState.STRONG_UP},
            "one_hour_up": m.trend_1h in {TrendState.UP, TrendState.STRONG_UP},
            "five_minute_pullback": m.return_5m is not None and c.minimum_pullback_return <= m.return_5m <= c.maximum_pullback_return,
            "fifteen_minute_pullback": m.return_15m is not None and c.minimum_pullback_return <= m.return_15m <= c.maximum_pullback_return,
            "broad_risk_on": m.breadth_positive_1h is not None and m.breadth_positive_1h >= c.minimum_breadth_1h
                and m.leadership in {LeadershipState.BROAD_PARTICIPATION, LeadershipState.ALT_LED_RISK_ON},
            "relative_strength": m.relative_strength_state in {RelativeStrengthState.STRONG, RelativeStrengthState.VERY_STRONG},
            "volatility_guard": m.volatility_15m not in {VolatilityState.EXTREME, VolatilityState.UNKNOWN},
        }
        action = ResearchActionV2.OPEN_LONG if all(conditions.values()) else ResearchActionV2.WATCH
        reasons = ("PULLBACK_IN_RISK_ON_CONFIRMED",) if action is ResearchActionV2.OPEN_LONG else ("PULLBACK_OR_HIGHER_TIMEFRAME_UNCONFIRMED",)
        return self.decision(evidence, action, reasons, conditions)
