from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from monster.market.models import Symbol
from monster.common.fingerprint import fingerprint
from monster.risk.exposure import cluster_for
from monster.risk.models import (
    PolicyState,
    RiskAction,
    RiskAssessment,
    RiskDecisionStatus,
    RiskEvaluationContext,
    RiskRequest,
    TradeDirection,
)
from monster.risk.reasons import RiskReason
from monster.risk.sizing import BPS, calculate_risk_sized_notional


ZERO = Decimal("0")


class RiskPolicyConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: str = "risk-v1"
    max_risk_per_thesis_pct: Decimal = Field(default=Decimal("0.005"), gt=0, le=1)
    max_notional_per_position_pct: Decimal = Field(default=Decimal("0.10"), gt=0, le=1)
    max_symbol_exposure_pct: Decimal = Field(default=Decimal("0.15"), gt=0, le=1)
    max_total_exposure_pct: Decimal = Field(default=Decimal("0.40"), gt=0, le=1)
    max_correlated_cluster_exposure_pct: Decimal = Field(default=Decimal("0.30"), gt=0, le=1)
    max_daily_loss_pct: Decimal = Field(default=Decimal("0.02"), gt=0, le=1)
    reduced_drawdown_pct: Decimal = Field(default=Decimal("0.05"), gt=0, le=1)
    max_drawdown_pct: Decimal = Field(default=Decimal("0.10"), gt=0, le=1)
    reduced_size_multiplier: Decimal = Field(default=Decimal("0.50"), gt=0, lt=1)
    max_open_positions: int = Field(default=5, ge=1, le=100)
    minimum_cash_reserve_pct: Decimal = Field(default=Decimal("0.20"), ge=0, lt=1)
    estimated_execution_cost_bps: Decimal = Field(default=Decimal("30"), ge=0, le=1000)
    account_snapshot_max_age_seconds: Decimal = Field(default=Decimal("5"), gt=0)
    correlated_clusters: dict[str, tuple[Symbol, ...]] = Field(
        default_factory=lambda: {"crypto_beta": tuple(Symbol)}
    )

    @model_validator(mode="after")
    def validate_thresholds(self) -> "RiskPolicyConfig":
        if self.reduced_drawdown_pct >= self.max_drawdown_pct:
            raise ValueError("reduced drawdown threshold must be below max drawdown")
        seen: set[Symbol] = set()
        for symbols in self.correlated_clusters.values():
            overlap = seen.intersection(symbols)
            if overlap:
                raise ValueError("a symbol cannot belong to multiple risk clusters")
            seen.update(symbols)
        return self


class RiskPolicy:
    def __init__(self, config: RiskPolicyConfig) -> None:
        self.config = config
        self._config_fingerprint = fingerprint(config)

    @property
    def config_fingerprint(self) -> str:
        self._ensure_config_unchanged()
        return self._config_fingerprint

    def _ensure_config_unchanged(self) -> None:
        if fingerprint(self.config) != self._config_fingerprint:
            raise ValueError("Risk policy config mutated after initialization")

    def policy_state(
        self,
        *,
        drawdown_pct: Decimal,
        daily_net_pnl: Decimal,
        risk_day_start_equity: Decimal,
    ) -> PolicyState:
        self._ensure_config_unchanged()
        daily_loss = max(ZERO, -daily_net_pnl)
        if (
            daily_loss >= risk_day_start_equity * self.config.max_daily_loss_pct
            or drawdown_pct >= self.config.max_drawdown_pct
        ):
            return PolicyState.HALTED
        if drawdown_pct >= self.config.reduced_drawdown_pct:
            return PolicyState.REDUCED
        return PolicyState.NORMAL

    def evaluate(self, request: RiskRequest, context: RiskEvaluationContext) -> RiskAssessment:
        self._ensure_config_unchanged()
        if request.intent.requested_action.reduces_risk:
            return self._evaluate_reduction(request, context)
        return self._evaluate_open(request, context)

    def _evaluate_reduction(
        self, request: RiskRequest, context: RiskEvaluationContext
    ) -> RiskAssessment:
        position = next(
            (
                item
                for item in context.portfolio.positions
                if item.position_id == request.intent.position_id
                and item.symbol is request.intent.symbol
            ),
            None,
        )
        if position is None:
            return self._rejected(
                request,
                context,
                RiskReason.POSITION_NOT_FOUND,
                RiskReason.UNPROVEN_RISK_REDUCTION,
            )
        approved = min(request.requested_notional_rub, position.notional_rub)
        status = (
            RiskDecisionStatus.APPROVED
            if approved == request.requested_notional_rub
            else RiskDecisionStatus.REDUCED
        )
        return RiskAssessment(
            status=status,
            requested_notional_rub=request.requested_notional_rub,
            approved_notional_rub=approved,
            allowed_loss_rub=ZERO,
            approved_risk_rub=ZERO,
            calculated_position_size=(
                ZERO
                if position.notional_rub <= ZERO
                else position.quantity * approved / position.notional_rub
            ),
            reason_codes=(RiskReason.RISK_REDUCING_ACTION.value,),
            violated_limits=(),
            policy_state=context.policy_state,
        )

    def _evaluate_open(
        self, request: RiskRequest, context: RiskEvaluationContext
    ) -> RiskAssessment:
        intent = request.intent
        if intent.direction is TradeDirection.SHORT:
            return self._rejected(request, context, RiskReason.SHORTS_UNSUPPORTED)
        if context.portfolio.is_stale(
            now=context.evaluated_at,
            max_age_seconds=self.config.account_snapshot_max_age_seconds,
        ):
            return self._rejected(request, context, RiskReason.STALE_ACCOUNT_STATE)
        if intent.created_at > context.evaluated_at:
            return self._rejected(request, context, RiskReason.FUTURE_INTENT)
        if intent.stop_price is None:
            return self._rejected(request, context, RiskReason.STOP_REQUIRED)
        if intent.direction is TradeDirection.LONG and intent.stop_price >= intent.entry_reference_price:
            return self._rejected(request, context, RiskReason.INVALID_LONG_STOP)
        if context.policy_state is PolicyState.HALTED:
            reason = (
                RiskReason.DAILY_LOSS_LIMIT
                if -context.portfolio.daily_net_pnl
                >= context.risk_day_start_equity * self.config.max_daily_loss_pct
                else RiskReason.DRAWDOWN_HALTED
            )
            return self._rejected(request, context, reason)
        if (
            context.exposure.open_positions + context.exposure.active_reservations
            >= self.config.max_open_positions
        ):
            return self._rejected(request, context, RiskReason.MAX_OPEN_POSITIONS)

        equity = context.portfolio.equity
        exposure = context.exposure
        thesis_risk = exposure.per_thesis_open_risk_rub.get(intent.thesis_id, ZERO)
        sizing = calculate_risk_sized_notional(
            equity=equity,
            risk_per_thesis_pct=self.config.max_risk_per_thesis_pct,
            entry_price=intent.entry_reference_price,
            stop_price=intent.stop_price,
            estimated_execution_cost_bps=self.config.estimated_execution_cost_bps,
            existing_thesis_risk_rub=thesis_risk,
        )
        cluster = cluster_for(intent.symbol, self.config.correlated_clusters)
        cost_multiplier = Decimal("1") + self.config.estimated_execution_cost_bps / BPS
        capacities: list[tuple[RiskReason, Decimal]] = [
            (RiskReason.THESIS_RISK_LIMIT, sizing.risk_sized_notional_rub),
            (
                RiskReason.POSITION_NOTIONAL_LIMIT,
                equity * self.config.max_notional_per_position_pct,
            ),
            (
                RiskReason.SYMBOL_EXPOSURE_LIMIT,
                equity * self.config.max_symbol_exposure_pct
                - exposure.per_symbol_exposure_rub.get(intent.symbol.value, ZERO),
            ),
            (
                RiskReason.TOTAL_EXPOSURE_LIMIT,
                equity * self.config.max_total_exposure_pct
                - exposure.total_gross_exposure_rub,
            ),
            (
                RiskReason.CLUSTER_EXPOSURE_LIMIT,
                equity * self.config.max_correlated_cluster_exposure_pct
                - exposure.per_cluster_exposure_rub.get(cluster, ZERO),
            ),
            (
                RiskReason.CASH_RESERVE_LIMIT,
                (
                    context.portfolio.cash
                    - equity * self.config.minimum_cash_reserve_pct
                    - exposure.active_reserved_notional_rub * cost_multiplier
                )
                / cost_multiplier,
            ),
        ]
        non_negative = [(reason, max(ZERO, value)) for reason, value in capacities]
        approved = min(
            [request.requested_notional_rub, *(value for _, value in non_negative)]
        )
        limiting = tuple(
            reason.value for reason, value in non_negative if value <= approved
        )
        reasons: list[str] = []
        if context.policy_state is PolicyState.REDUCED:
            approved *= self.config.reduced_size_multiplier
            reasons.append(RiskReason.DRAWDOWN_REDUCED.value)
        if approved <= ZERO:
            return self._rejected(
                request,
                context,
                *(RiskReason(item) for item in limiting),
                RiskReason.NO_ADDITIONAL_CAPACITY,
                allowed_loss=sizing.allowed_loss_rub,
            )
        status = (
            RiskDecisionStatus.APPROVED
            if approved == request.requested_notional_rub
            else RiskDecisionStatus.REDUCED
        )
        reasons.append(
            RiskReason.WITHIN_LIMITS.value
            if status is RiskDecisionStatus.APPROVED
            else RiskReason.REQUEST_REDUCED.value
        )
        approved_risk = approved * sizing.total_risk_fraction
        quantity = approved / (intent.entry_reference_price * request.rub_per_usdt)
        return RiskAssessment(
            status=status,
            requested_notional_rub=request.requested_notional_rub,
            approved_notional_rub=approved,
            allowed_loss_rub=sizing.allowed_loss_rub,
            approved_risk_rub=approved_risk,
            calculated_position_size=quantity,
            reason_codes=tuple(reasons),
            violated_limits=limiting if status is RiskDecisionStatus.REDUCED else (),
            policy_state=context.policy_state,
        )

    @staticmethod
    def _rejected(
        request: RiskRequest,
        context: RiskEvaluationContext,
        *reasons: RiskReason,
        allowed_loss: Decimal = ZERO,
    ) -> RiskAssessment:
        codes = tuple(reason.value for reason in reasons)
        return RiskAssessment(
            status=RiskDecisionStatus.REJECTED,
            requested_notional_rub=request.requested_notional_rub,
            approved_notional_rub=ZERO,
            allowed_loss_rub=allowed_loss,
            approved_risk_rub=ZERO,
            calculated_position_size=ZERO,
            reason_codes=codes,
            violated_limits=codes,
            policy_state=context.policy_state,
        )
