from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from statistics import median

from pydantic import BaseModel, ConfigDict, Field

from monster.decision.models import DecisionAction, DecisionAuditRecord, DecisionCounts
from monster.decision.policy import DecisionPolicyConfig
from monster.decision.reasons import DecisionReason
from monster.experiment.models import ExperimentMetrics, GateDiagnostics
from monster.features.models import FeatureState
from monster.paper.models import PaperAction, PaperFill
from monster.risk.models import RiskDecisionStatus
from monster.scanner.models import ScanState


ZERO = Decimal("0")


class OpenTradeState(BaseModel):
    model_config = ConfigDict(frozen=True)

    opened_at: datetime
    realized_pnl_rub: Decimal = ZERO


class StreamingMetricsState(BaseModel):
    model_config = ConfigDict(frozen=True)

    starting_equity_rub: Decimal
    latest_equity_rub: Decimal
    peak_equity_rub: Decimal
    max_drawdown_rub: Decimal = Field(default=ZERO, ge=0)
    drawdown_sum_rub: Decimal = Field(default=ZERO, ge=0)
    equity_observations: int = Field(default=0, ge=0)
    drawdown_started_at_observation: int | None = Field(default=None, ge=0)
    max_recovery_observations: int | None = Field(default=None, ge=0)
    exposure_seconds: Decimal = Field(default=ZERO, ge=0)
    fees_rub: Decimal = Field(default=ZERO, ge=0)
    spread_slippage_costs_rub: Decimal = Field(default=ZERO, ge=0)
    turnover_rub: Decimal = Field(default=ZERO, ge=0)
    decision_counts: dict[str, int] = Field(default_factory=dict)
    risk_counts: dict[str, int] = Field(default_factory=dict)
    open_trades: dict[str, OpenTradeState] = Field(default_factory=dict)
    completed_trade_pnls: tuple[Decimal, ...] = ()
    holding_seconds: tuple[Decimal, ...] = ()
    execution_risk_mismatches: int = Field(default=0, ge=0)
    integrity_counts: dict[str, int] = Field(default_factory=dict)


class GateAccumulatorState(BaseModel):
    model_config = ConfigDict(frozen=True)

    passed: dict[str, int] = Field(default_factory=dict)
    confirmations: dict[str, int] = Field(default_factory=dict)
    blockers: dict[str, int] = Field(default_factory=dict)
    risk: dict[str, int] = Field(default_factory=dict)
    valid_open_setups: int = Field(default=0, ge=0)


class StreamingMetricsAccumulator:
    """Bounded by open positions and completed trades, never by market steps."""

    def __init__(self, state: StreamingMetricsState) -> None:
        self.state = state

    @classmethod
    def create(cls, starting_equity: Decimal) -> "StreamingMetricsAccumulator":
        return cls(
            StreamingMetricsState(
                starting_equity_rub=starting_equity,
                latest_equity_rub=starting_equity,
                peak_equity_rub=starting_equity,
            )
        )

    def observe_equity(self, equity: Decimal) -> None:
        state = self.state
        index = state.equity_observations
        peak = state.peak_equity_rub
        drawdown_start = state.drawdown_started_at_observation
        max_recovery = state.max_recovery_observations
        if equity >= peak:
            peak = equity
            if drawdown_start is not None:
                recovery = index - drawdown_start
                max_recovery = max(max_recovery or recovery, recovery)
                drawdown_start = None
        elif drawdown_start is None:
            drawdown_start = index
        drawdown = peak - equity
        self.state = state.model_copy(
            update={
                "latest_equity_rub": equity,
                "peak_equity_rub": peak,
                "max_drawdown_rub": max(state.max_drawdown_rub, drawdown),
                "drawdown_sum_rub": state.drawdown_sum_rub + drawdown,
                "equity_observations": index + 1,
                "drawdown_started_at_observation": drawdown_start,
                "max_recovery_observations": max_recovery,
            }
        )

    def observe_record(
        self, record: DecisionAuditRecord, fill: PaperFill | None
    ) -> None:
        state = self.state
        decisions = dict(state.decision_counts)
        action = record.decision.action.value
        decisions[action] = decisions.get(action, 0) + 1
        risk = dict(state.risk_counts)
        if record.risk_status:
            risk[record.risk_status] = risk.get(record.risk_status, 0) + 1
        mismatch = state.execution_risk_mismatches
        integrity = dict(state.integrity_counts)
        if fill is not None and record.risk_status not in {
            RiskDecisionStatus.APPROVED.value,
            RiskDecisionStatus.REDUCED.value,
        }:
            mismatch += 1
            integrity["execution_risk_mismatch"] = (
                integrity.get("execution_risk_mismatch", 0) + 1
            )
        update = {
            "decision_counts": decisions,
            "risk_counts": risk,
            "execution_risk_mismatches": mismatch,
            "integrity_counts": integrity,
        }
        self.state = state.model_copy(update=update)
        if fill is not None:
            self.observe_fill(fill)

    def observe_fill(self, fill: PaperFill) -> None:
        state = self.state
        open_trades = dict(state.open_trades)
        pnls = list(state.completed_trade_pnls)
        holdings = list(state.holding_seconds)
        filled = fill.filled_quantity is not None and fill.filled_quantity > ZERO
        if fill.position_id is not None and filled:
            if fill.action is PaperAction.OPEN_LONG:
                open_trades.setdefault(
                    fill.position_id, OpenTradeState(opened_at=fill.timestamp)
                )
            elif fill.action in {PaperAction.PARTIAL_CLOSE, PaperAction.CLOSE}:
                trade = open_trades.get(fill.position_id)
                if trade is not None:
                    trade = trade.model_copy(
                        update={
                            "realized_pnl_rub": (
                                trade.realized_pnl_rub + fill.realized_pnl_rub
                            )
                        }
                    )
                    if fill.action is PaperAction.CLOSE:
                        pnls.append(trade.realized_pnl_rub)
                        holdings.append(
                            Decimal(str((fill.timestamp - trade.opened_at).total_seconds()))
                        )
                        open_trades.pop(fill.position_id, None)
                    else:
                        open_trades[fill.position_id] = trade
        turnover = state.turnover_rub
        if filled:
            turnover += (
                fill.execution_price_usdt
                * (fill.filled_quantity or ZERO)
                * fill.rub_per_usdt
            )
        self.state = state.model_copy(
            update={
                "fees_rub": state.fees_rub + fill.fee_rub,
                "spread_slippage_costs_rub": (
                    state.spread_slippage_costs_rub
                    + (fill.spread_cost_rub + fill.slippage_cost_rub)
                ),
                "turnover_rub": turnover,
                "open_trades": open_trades,
                "completed_trade_pnls": tuple(pnls),
                "holding_seconds": tuple(holdings),
            }
        )

    def set_exposure(self, exposure_time: timedelta) -> None:
        self.state = self.state.model_copy(
            update={
                "exposure_seconds": Decimal(str(exposure_time.total_seconds()))
            }
        )

    def result(
        self,
        *,
        ending_equity: Decimal,
        evaluation_duration: timedelta,
        step: timedelta,
    ) -> ExperimentMetrics:
        state = self.state
        pnls = state.completed_trade_pnls
        wins = [value for value in pnls if value > ZERO]
        losses = [value for value in pnls if value < ZERO]
        gross_profit = sum(wins, ZERO)
        gross_loss = abs(sum(losses, ZERO))
        trade_count = len(pnls)
        counts = state.decision_counts
        risk = state.risk_counts
        return ExperimentMetrics(
            starting_equity_rub=state.starting_equity_rub,
            ending_equity_rub=ending_equity,
            absolute_return_rub=ending_equity - state.starting_equity_rub,
            percentage_return=(
                ending_equity - state.starting_equity_rub
            ) / state.starting_equity_rub,
            gross_pnl_rub=sum(pnls, ZERO),
            gross_profit_rub=gross_profit,
            gross_loss_rub=gross_loss,
            net_pnl_rub=ending_equity - state.starting_equity_rub,
            fees_rub=state.fees_rub,
            spread_slippage_costs_rub=state.spread_slippage_costs_rub,
            trade_count=trade_count,
            win_count=len(wins),
            loss_count=len(losses),
            win_rate=(Decimal(len(wins)) / trade_count if trade_count else None),
            gross_expectancy_rub=(
                sum(pnls, ZERO) / trade_count if trade_count else None
            ),
            net_expectancy_after_fees_rub=(
                (ending_equity - state.starting_equity_rub) / trade_count
                if trade_count
                else None
            ),
            average_win_rub=(gross_profit / len(wins) if wins else None),
            average_loss_rub=(sum(losses, ZERO) / len(losses) if losses else None),
            largest_win_rub=max(wins) if wins else None,
            largest_loss_rub=min(losses) if losses else None,
            profit_factor=(gross_profit / gross_loss if gross_loss > ZERO else None),
            max_drawdown_rub=state.max_drawdown_rub,
            max_drawdown_pct=(
                state.max_drawdown_rub / state.peak_equity_rub
                if state.peak_equity_rub > ZERO
                else ZERO
            ),
            average_drawdown_rub=(
                state.drawdown_sum_rub / state.equity_observations
                if state.equity_observations
                else ZERO
            ),
            recovery_time=(
                step * state.max_recovery_observations
                if state.max_recovery_observations is not None
                else None
            ),
            exposure_ratio=(
                min(
                    Decimal("1"),
                    state.exposure_seconds
                    / Decimal(str(evaluation_duration.total_seconds())),
                )
                if evaluation_duration > timedelta(0)
                else ZERO
            ),
            turnover_rub=state.turnover_rub,
            average_holding_time=(
                timedelta(seconds=float(sum(state.holding_seconds, ZERO) / trade_count))
                if trade_count
                else None
            ),
            median_holding_time=(
                timedelta(seconds=float(median(state.holding_seconds)))
                if state.holding_seconds
                else None
            ),
            decisions=DecisionCounts(
                total=sum(counts.values()),
                watch=counts.get(DecisionAction.WATCH.value, 0),
                open_long=counts.get(DecisionAction.OPEN_LONG.value, 0),
                hold=counts.get(DecisionAction.HOLD.value, 0),
                partial_close=counts.get(DecisionAction.PARTIAL_CLOSE.value, 0),
                close=counts.get(DecisionAction.CLOSE.value, 0),
                no_action=counts.get(DecisionAction.NO_ACTION.value, 0),
            ),
            risk_approved=risk.get(RiskDecisionStatus.APPROVED.value, 0),
            risk_reduced=risk.get(RiskDecisionStatus.REDUCED.value, 0),
            risk_rejected=risk.get(RiskDecisionStatus.REJECTED.value, 0),
        )


class StreamingGateAccumulator:
    def __init__(
        self, config: DecisionPolicyConfig, state: GateAccumulatorState | None = None
    ) -> None:
        self.config = config
        self.state = state or GateAccumulatorState()

    def observe(self, record: DecisionAuditRecord) -> None:
        passed = dict(self.state.passed)
        confirmations = dict(self.state.confirmations)
        blockers = dict(self.state.blockers)
        risk = dict(self.state.risk)
        valid_open = self.state.valid_open_setups
        decision = record.decision
        snapshot = decision.input_snapshot
        _increment(passed, "evaluated")
        if snapshot.position is not None:
            _increment(blockers, "existing_position")
        unavailable = (
            snapshot.feature_snapshot.data_quality.state is not FeatureState.READY
            or snapshot.feature_snapshot.features is None
            or not snapshot.feature_snapshot.data_quality.is_fresh
            or not snapshot.market_is_fresh
            or snapshot.scan_result.state is ScanState.UNAVAILABLE
        )
        if unavailable:
            _increment(blockers, "stale_or_unavailable_data")
            _observe_risk(record, risk, blockers)
            self.state = self.state.model_copy(
                update={"passed": passed, "blockers": blockers, "risk": risk}
            )
            return
        scanner_gate = snapshot.scan_result.state in {
            ScanState.INTERESTING,
            ScanState.HIGH_ATTENTION,
        }
        if scanner_gate:
            _increment(passed, "scanner")
        else:
            # Preserve the Phase 6.5 persisted diagnostic vocabulary exactly.
            _increment(blockers, "scanner_gate_failed")
        features = snapshot.feature_snapshot.features
        assert features is not None
        close = Decimal(str(features.market_structure.current_close))
        flags = {
            "momentum": (
                Decimal(str(features.returns.return_5m)) >= self.config.minimum_return_5m
                and Decimal(str(features.returns.return_15m))
                >= self.config.minimum_return_15m
                and Decimal(str(features.momentum.momentum_15m)) / close
                >= self.config.minimum_momentum_15m_pct
            ),
            "trend": (
                Decimal(str(features.market_structure.ema_20_vs_ema_50))
                >= self.config.minimum_ema_20_vs_50
                and Decimal(str(features.market_structure.distance_from_sma_20))
                > self.config.minimum_distance_from_sma_20
                and Decimal(str(features.market_structure.distance_from_sma_50))
                > self.config.minimum_distance_from_sma_50
            ),
            "volume": (
                Decimal(str(features.volume.volume_ratio))
                >= self.config.minimum_volume_ratio
                or Decimal(str(features.volume.volume_zscore))
                >= self.config.minimum_volume_zscore
            ),
            "volatility": (
                Decimal(str(features.volatility.realized_60m))
                <= self.config.maximum_realized_volatility_60m
                and Decimal(str(features.volatility.atr_14)) / close
                <= self.config.maximum_atr_pct
            ),
            "rsi": self.config.minimum_rsi
            <= Decimal(str(features.rsi_14))
            <= self.config.maximum_rsi,
            "structure": (
                self.config.minimum_bollinger_position
                <= Decimal(str(features.bollinger.position))
                <= self.config.maximum_bollinger_position
                and Decimal(str(features.market_structure.distance_from_sma_20))
                <= self.config.maximum_distance_from_sma_20
            ),
        }
        for name, value in flags.items():
            _pass_or_block(value, name, passed, blockers)
        count = sum(flags.values())
        _increment(confirmations, f"{count}/6")
        if count < self.config.minimum_confirmations:
            _increment(blockers, "insufficient_confirmations")
        if DecisionReason.INVALID_MARKET_STOP.value in decision.reason_codes:
            _increment(blockers, "invalid_stop")
        if decision.action is DecisionAction.OPEN_LONG:
            valid_open += 1
        _observe_risk(record, risk, blockers)
        self.state = self.state.model_copy(
            update={
                "passed": passed,
                "confirmations": confirmations,
                "blockers": blockers,
                "risk": risk,
                "valid_open_setups": valid_open,
            }
        )

    def result(self) -> GateDiagnostics:
        state = self.state
        return GateDiagnostics(
            evaluated_states=state.passed.get("evaluated", 0),
            scanner_gate_passed=state.passed.get("scanner", 0),
            momentum_passed=state.passed.get("momentum", 0),
            trend_passed=state.passed.get("trend", 0),
            volume_passed=state.passed.get("volume", 0),
            volatility_passed=state.passed.get("volatility", 0),
            rsi_passed=state.passed.get("rsi", 0),
            structure_passed=state.passed.get("structure", 0),
            confirmation_distribution={
                f"{count}/6": state.confirmations.get(f"{count}/6", 0)
                for count in range(7)
            },
            valid_open_setups=state.valid_open_setups,
            risk_approved=state.risk.get(RiskDecisionStatus.APPROVED.value, 0),
            risk_reduced=state.risk.get(RiskDecisionStatus.REDUCED.value, 0),
            risk_rejected=state.risk.get(RiskDecisionStatus.REJECTED.value, 0),
            blocker_counts=dict(sorted(state.blockers.items())),
        )


def _increment(values: dict[str, int], key: str) -> None:
    values[key] = values.get(key, 0) + 1


def _pass_or_block(
    value: bool, name: str, passed: dict[str, int], blockers: dict[str, int]
) -> None:
    _increment(passed if value else blockers, name if value else f"{name}_failed")


def _observe_risk(
    record: DecisionAuditRecord, risk: dict[str, int], blockers: dict[str, int]
) -> None:
    if record.risk_status:
        _increment(risk, record.risk_status)
    if record.risk_status == RiskDecisionStatus.REJECTED.value:
        _increment(blockers, "risk_rejected")
