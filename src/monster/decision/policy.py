from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from monster.decision.fingerprint import (
    decision_input_fingerprint,
    deterministic_decision_id,
    deterministic_thesis_id,
)
from monster.decision.models import (
    DecisionAction,
    DecisionContext,
    DecisionResult,
)
from monster.decision.reasons import DecisionReason
from monster.features.models import FeatureState
from monster.scanner.models import ScanState


ZERO = Decimal("0")
ONE = Decimal("1")


class DecisionPolicyConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: str = "baseline-v1"
    minimum_return_5m: Decimal = Decimal("0.002")
    minimum_return_15m: Decimal = Decimal("0")
    minimum_momentum_15m_pct: Decimal = Decimal("0.004")
    minimum_ema_20_vs_50: Decimal = Decimal("0.001")
    minimum_distance_from_sma_20: Decimal = Decimal("0")
    minimum_distance_from_sma_50: Decimal = Decimal("0")
    minimum_volume_ratio: Decimal = Decimal("1.10")
    minimum_volume_zscore: Decimal = Decimal("0.50")
    maximum_realized_volatility_60m: Decimal = Decimal("0.01")
    maximum_atr_pct: Decimal = Decimal("0.04")
    minimum_rsi: Decimal = Decimal("52")
    maximum_rsi: Decimal = Decimal("72")
    minimum_bollinger_position: Decimal = Decimal("0.45")
    maximum_bollinger_position: Decimal = Decimal("0.95")
    maximum_distance_from_sma_20: Decimal = Decimal("0.06")
    minimum_confirmations: int = Field(default=5, ge=2, le=6)
    stop_atr_multiple: Decimal = Field(default=Decimal("2"), gt=0)
    support_buffer_atr: Decimal = Field(default=Decimal("0.25"), ge=0)
    take_profit_reward_risk: Decimal = Field(default=Decimal("2"), gt=0)
    partial_close_reward_risk: Decimal = Field(default=Decimal("1"), gt=0)
    partial_close_fraction: Decimal = Field(default=Decimal("0.5"), gt=0, lt=1)
    max_holding_period: timedelta = Field(default=timedelta(minutes=60), gt=timedelta(0))
    opposite_momentum_15m_pct: Decimal = Decimal("-0.008")
    maximum_price_snapshot_deviation_pct: Decimal = Field(
        default=Decimal("0.001"), ge=0
    )

    @model_validator(mode="after")
    def validate_ranges(self) -> "DecisionPolicyConfig":
        if self.minimum_rsi >= self.maximum_rsi:
            raise ValueError("minimum RSI must be below maximum RSI")
        if self.minimum_bollinger_position >= self.maximum_bollinger_position:
            raise ValueError("minimum Bollinger position must be below maximum")
        if self.partial_close_reward_risk >= self.take_profit_reward_risk:
            raise ValueError("partial close target must be below full take profit")
        return self


class BaselineDecisionPolicy:
    """Pure long-only baseline. Scanner attention is never treated as direction."""

    def __init__(self, config: DecisionPolicyConfig | None = None) -> None:
        self.config = config or DecisionPolicyConfig()

    def decide(self, context: DecisionContext) -> DecisionResult:
        unavailable = self._unavailable_reasons(context)
        if unavailable:
            return self._result(
                context,
                action=DecisionAction.NO_ACTION,
                confidence=ZERO,
                reasons=unavailable,
                thesis_id=(context.position.thesis_id if context.position else None),
            )
        if context.position is not None:
            return self._manage_position(context)
        return self._evaluate_entry(context)

    def _unavailable_reasons(
        self, context: DecisionContext
    ) -> tuple[DecisionReason, ...]:
        reasons: list[DecisionReason] = []
        quality = context.feature_snapshot.data_quality
        if quality.state is not FeatureState.READY or context.feature_snapshot.features is None:
            reasons.append(DecisionReason.FEATURE_DATA_UNAVAILABLE)
        elif not quality.is_fresh:
            reasons.append(DecisionReason.FEATURE_DATA_STALE)
        if context.scan_result.state is ScanState.UNAVAILABLE:
            reasons.append(DecisionReason.SCANNER_UNAVAILABLE)
        if not context.market_is_fresh:
            reasons.append(DecisionReason.MARKET_DATA_STALE)
        if context.feature_snapshot.features is not None:
            feature_price = Decimal(
                str(context.feature_snapshot.features.market_structure.current_close)
            )
            deviation = abs(context.current_price - feature_price) / context.current_price
            if deviation > self.config.maximum_price_snapshot_deviation_pct:
                reasons.append(DecisionReason.MARKET_DATA_STALE)
        return tuple(dict.fromkeys(reasons))

    def _evaluate_entry(self, context: DecisionContext) -> DecisionResult:
        if context.evaluation_end:
            return self._result(
                context,
                action=DecisionAction.NO_ACTION,
                confidence=ZERO,
                reasons=(DecisionReason.FINAL_STEP_NO_ENTRY,),
            )
        if context.scan_result.state not in {
            ScanState.INTERESTING,
            ScanState.HIGH_ATTENTION,
        }:
            return self._result(
                context,
                action=DecisionAction.NO_ACTION,
                confidence=ZERO,
                reasons=(DecisionReason.SCANNER_BELOW_ENTRY_STATE,),
            )

        features = context.feature_snapshot.features
        assert features is not None
        close = Decimal(str(features.market_structure.current_close))
        momentum_15m_pct = Decimal(str(features.momentum.momentum_15m)) / close
        momentum = (
            Decimal(str(features.returns.return_5m)) >= self.config.minimum_return_5m
            and Decimal(str(features.returns.return_15m)) >= self.config.minimum_return_15m
            and momentum_15m_pct >= self.config.minimum_momentum_15m_pct
        )
        trend = (
            Decimal(str(features.market_structure.ema_20_vs_ema_50))
            >= self.config.minimum_ema_20_vs_50
            and Decimal(str(features.market_structure.distance_from_sma_20))
            > self.config.minimum_distance_from_sma_20
            and Decimal(str(features.market_structure.distance_from_sma_50))
            > self.config.minimum_distance_from_sma_50
        )
        volume = (
            Decimal(str(features.volume.volume_ratio)) >= self.config.minimum_volume_ratio
            or Decimal(str(features.volume.volume_zscore))
            >= self.config.minimum_volume_zscore
        )
        atr_pct = Decimal(str(features.volatility.atr_14)) / close
        volatility = (
            Decimal(str(features.volatility.realized_60m))
            <= self.config.maximum_realized_volatility_60m
            and atr_pct <= self.config.maximum_atr_pct
        )
        rsi = self.config.minimum_rsi <= Decimal(str(features.rsi_14)) <= self.config.maximum_rsi
        structure = (
            self.config.minimum_bollinger_position
            <= Decimal(str(features.bollinger.position))
            <= self.config.maximum_bollinger_position
            and Decimal(str(features.market_structure.distance_from_sma_20))
            <= self.config.maximum_distance_from_sma_20
        )
        confirmations = (momentum, trend, volume, volatility, rsi, structure)
        reason_codes = [DecisionReason.SCANNER_CANDIDATE]
        pairs = (
            (momentum, DecisionReason.MOMENTUM_CONFIRMED, DecisionReason.MOMENTUM_NOT_CONFIRMED),
            (trend, DecisionReason.TREND_CONFIRMED, DecisionReason.TREND_NOT_CONFIRMED),
            (volume, DecisionReason.VOLUME_CONFIRMED, DecisionReason.VOLUME_NOT_CONFIRMED),
            (
                volatility,
                DecisionReason.VOLATILITY_ACCEPTABLE,
                DecisionReason.VOLATILITY_TOO_HIGH,
            ),
            (rsi, DecisionReason.RSI_ACCEPTABLE, DecisionReason.RSI_EXTREME),
            (
                structure,
                DecisionReason.ENTRY_STRUCTURE_ACCEPTABLE,
                DecisionReason.ENTRY_STRUCTURE_POOR,
            ),
        )
        reason_codes.extend(success if passed else failure for passed, success, failure in pairs)
        confirmation_count = sum(confirmations)
        confidence = Decimal(confirmation_count) / Decimal(len(confirmations))
        if not momentum:
            if momentum_15m_pct < ZERO:
                reason_codes.append(DecisionReason.NEGATIVE_DIRECTION)
            reason_codes.append(DecisionReason.WATCH_CANDIDATE)
            return self._result(
                context,
                action=DecisionAction.WATCH,
                confidence=confidence,
                reasons=tuple(reason_codes),
            )
        if not trend or confirmation_count < self.config.minimum_confirmations:
            reason_codes.extend(
                (DecisionReason.INSUFFICIENT_CONFIRMATIONS, DecisionReason.WATCH_CANDIDATE)
            )
            return self._result(
                context,
                action=DecisionAction.WATCH,
                confidence=confidence,
                reasons=tuple(reason_codes),
            )

        stop = self._market_stop(context)
        if stop is None:
            reason_codes.extend(
                (DecisionReason.INVALID_MARKET_STOP, DecisionReason.WATCH_CANDIDATE)
            )
            return self._result(
                context,
                action=DecisionAction.WATCH,
                confidence=confidence,
                reasons=tuple(reason_codes),
            )
        risk_distance = context.current_price - stop
        target = context.current_price + risk_distance * self.config.take_profit_reward_risk
        reason_codes.extend(
            (DecisionReason.VALID_MARKET_STOP, DecisionReason.OPEN_BASELINE_LONG)
        )
        return self._result(
            context,
            action=DecisionAction.OPEN_LONG,
            confidence=confidence,
            reasons=tuple(reason_codes),
            stop=stop,
            target=target,
            invalidation="close_at_or_below_stop_or_on_opposite_market_structure",
            max_holding=self.config.max_holding_period,
            create_thesis=True,
        )

    def _market_stop(self, context: DecisionContext) -> Decimal | None:
        features = context.feature_snapshot.features
        assert features is not None
        atr = Decimal(str(features.volatility.atr_14))
        recent_low = Decimal(str(features.market_structure.recent_20_low))
        if atr <= ZERO or recent_low <= ZERO:
            return None
        atr_stop = context.current_price - atr * self.config.stop_atr_multiple
        structure_stop = recent_low - atr * self.config.support_buffer_atr
        stop = max(atr_stop, structure_stop)
        if stop <= ZERO or stop >= context.current_price:
            return None
        return stop

    def _manage_position(self, context: DecisionContext) -> DecisionResult:
        position = context.position
        assert position is not None
        thesis = context.thesis
        if thesis is None:
            return self._result(
                context,
                action=DecisionAction.CLOSE,
                confidence=ONE,
                reasons=(DecisionReason.THESIS_MISSING,),
                thesis_id=position.thesis_id,
                invalidation="thesis_state_unavailable",
            )
        common = {
            "thesis_id": thesis.thesis_id,
            "stop": thesis.stop_reference,
            "target": thesis.take_profit_reference,
            "invalidation": thesis.invalidation,
            "max_holding": thesis.max_holding_period,
        }
        if context.evaluation_end:
            return self._result(
                context,
                action=DecisionAction.CLOSE,
                confidence=ONE,
                reasons=(DecisionReason.EVALUATION_PERIOD_END,),
                **common,
            )
        if context.current_price <= thesis.stop_reference:
            return self._result(
                context,
                action=DecisionAction.CLOSE,
                confidence=ONE,
                reasons=(DecisionReason.STOP_HIT,),
                **common,
            )
        if position.age >= thesis.max_holding_period:
            return self._result(
                context,
                action=DecisionAction.CLOSE,
                confidence=ONE,
                reasons=(DecisionReason.MAX_HOLDING_PERIOD,),
                **common,
            )
        if (
            thesis.take_profit_reference is not None
            and context.current_price >= thesis.take_profit_reference
        ):
            return self._result(
                context,
                action=DecisionAction.CLOSE,
                confidence=ONE,
                reasons=(DecisionReason.TAKE_PROFIT_HIT,),
                **common,
            )
        features = context.feature_snapshot.features
        assert features is not None
        close = Decimal(str(features.market_structure.current_close))
        momentum_15m_pct = Decimal(str(features.momentum.momentum_15m)) / close
        opposite = (
            momentum_15m_pct <= self.config.opposite_momentum_15m_pct
            and Decimal(str(features.market_structure.ema_20_vs_ema_50)) < ZERO
            and Decimal(str(features.market_structure.distance_from_sma_50)) < ZERO
        )
        if opposite:
            return self._result(
                context,
                action=DecisionAction.CLOSE,
                confidence=Decimal("0.9"),
                reasons=(DecisionReason.OPPOSITE_MARKET_STRUCTURE,),
                **common,
            )
        initial_risk = position.entry_price - thesis.stop_reference
        partial_target = (
            position.entry_price + initial_risk * self.config.partial_close_reward_risk
        )
        if (
            initial_risk > ZERO
            and not position.partial_exit_taken
            and context.current_price >= partial_target
        ):
            return self._result(
                context,
                action=DecisionAction.PARTIAL_CLOSE,
                confidence=Decimal("0.8"),
                reasons=(DecisionReason.PARTIAL_PROFIT_TARGET,),
                **common,
            )
        return self._result(
            context,
            action=DecisionAction.HOLD,
            confidence=Decimal("0.5"),
            reasons=(DecisionReason.THESIS_CONTINUES,),
            **common,
        )

    def _result(
        self,
        context: DecisionContext,
        *,
        action: DecisionAction,
        confidence: Decimal,
        reasons: tuple[DecisionReason, ...] | list[DecisionReason],
        thesis_id: str | None = None,
        stop: Decimal | None = None,
        target: Decimal | None = None,
        invalidation: str | None = None,
        max_holding: timedelta | None = None,
        create_thesis: bool = False,
    ) -> DecisionResult:
        policy_snapshot = self.config.model_dump(mode="json")
        fingerprint = decision_input_fingerprint(
            context,
            version=self.config.version,
            policy_snapshot=policy_snapshot,
        )
        decision_id = deterministic_decision_id(
            symbol=context.symbol.value,
            as_of=context.as_of.isoformat(),
            version=self.config.version,
            fingerprint=fingerprint,
        )
        if create_thesis:
            thesis_id = deterministic_thesis_id(decision_id)
        return DecisionResult(
            decision_id=decision_id,
            symbol=context.symbol,
            as_of=context.as_of,
            action=action,
            confidence=confidence,
            thesis_id=thesis_id,
            reason_codes=tuple(reason.value for reason in reasons),
            invalidation=invalidation,
            stop_reference=stop,
            take_profit_reference=target,
            max_holding_period=max_holding,
            decision_version=self.config.version,
            policy_snapshot=policy_snapshot,
            input_fingerprint=fingerprint,
            input_snapshot=context.input_snapshot(),
        )
