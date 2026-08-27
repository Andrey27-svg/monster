from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import combinations

from monster.common.fingerprint import fingerprint
from monster.experiment.models import ResourcePolicy
from monster.experiment.resource import ResourceGovernor
from monster.features.calculator import FeatureCalculator
from monster.market.models import Candle, Symbol
from monster.paper.execution import FixedRubUsdtConverter
from monster.paper.models import PositionState, PositionStatus
from monster.replay.engine import CandleHistoricalExecutionModel
from monster.replay.models import ReplayConfig
from monster.replay.source import ReplayMarketDataset
from monster.risk.models import RiskDecisionStatus
from monster.strategy_research.exit_policy import initial_stop, shared_exit_decision
from monster.strategy_research.metrics import exploratory_verdict, strategy_metrics
from monster.strategy_research.models import (
    BenchmarkReturns, ResearchAction, ResearchComparison, ResearchManifest,
    ResearchMarketState, ResearchTrade, SharedExitConfig,
    StrategyOverlap, StrategyResearchReport,
)
from monster.strategy_research.risk import (
    ResearchRiskAdapter, ResearchRiskPosition, ResearchRiskState,
)
from monster.strategy_research.strategies import ResearchStrategy


ZERO = Decimal("0")


@dataclass
class OpenPosition:
    position_id: str
    thesis_id: str
    symbol: Symbol
    opened_at: datetime
    entry_reference: Decimal
    entry_execution: Decimal
    stop_price: Decimal
    original_quantity: Decimal
    quantity: Decimal
    initial_notional: Decimal
    entry_fee: Decimal
    accumulated_fees: Decimal
    spread_slippage_costs: Decimal
    turnover: Decimal
    realized_gross: Decimal = ZERO
    partial_taken: bool = False


@dataclass
class Portfolio:
    strategy_id: str
    starting: Decimal
    cash: Decimal
    positions: dict[Symbol, OpenPosition] = field(default_factory=dict)
    trades: list[ResearchTrade] = field(default_factory=list)
    equity_curve: list[Decimal] = field(default_factory=list)
    exposure_minutes: int = 0
    rejection_count: int = 0
    action_counts: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    entry_keys: set[tuple[Symbol, datetime]] = field(default_factory=set)
    high_water_mark: Decimal = ZERO
    risk_day: date | None = None
    risk_day_start_equity: Decimal = ZERO
    daily_net_pnl: Decimal = ZERO
    realized_gross: Decimal = ZERO
    total_fees: Decimal = ZERO


class StrategyResearchRunner:
    """One shared point-in-time market pass feeding isolated portfolios."""

    def __init__(self, *, manifest: ResearchManifest, dataset: ReplayMarketDataset,
                 config: ReplayConfig, strategies: tuple[ResearchStrategy, ...],
                 risk_adapter: ResearchRiskAdapter,
                 exit_config: SharedExitConfig,
                 calculator: FeatureCalculator | None = None,
                 governor: ResourceGovernor | None = None) -> None:
        self.manifest = manifest
        self.dataset = dataset
        self.config = config
        self.strategies = strategies
        self.risk = risk_adapter
        self.exit = exit_config
        self.calculator = calculator or FeatureCalculator()
        self.governor = governor or ResourceGovernor(manifest.resource_policy)
        self.execution = CandleHistoricalExecutionModel(config.execution)
        self.converter = FixedRubUsdtConverter(config.rub_per_usdt)
        self.portfolios = {
            strategy.spec.strategy_id: Portfolio(
                strategy_id=strategy.spec.strategy_id,
                starting=config.starting_balance_rub,
                cash=config.starting_balance_rub,
                high_water_mark=config.starting_balance_rub,
                risk_day_start_equity=config.starting_balance_rub,
            ) for strategy in strategies
        }
        self._previous_volatility: dict[Symbol, float] = {}

    async def run(self) -> ResearchComparison:
        wall_started = datetime.now(UTC)
        perf_started = time.perf_counter()
        total_steps = int((self.config.end_time - self.config.start_time) / self.config.step)
        for step_number in range(1, total_steps + 1):
            as_of = self.config.start_time + self.config.step * step_number
            await self.dataset.prepare(as_of=as_of, history_limit=self.config.warmup_candles)
            snapshots = {}
            histories = {}
            candles = {}
            for symbol in self.config.symbols:
                history = self.dataset.visible_candles(
                    symbol, as_of=as_of, limit=self.config.warmup_candles
                )
                histories[symbol] = history
                candles[symbol] = history[-1]
                snapshots[symbol] = self.calculator.calculate(
                    history, symbol=symbol, timeframe=self.config.timeframe,
                    as_of=as_of, now=as_of,
                )
            benchmark = self._benchmark(snapshots, as_of)
            states = {
                symbol: self._market_state(
                    symbol=symbol, as_of=as_of, snapshot=snapshots[symbol],
                    history=histories[symbol], benchmark=benchmark,
                ) for symbol in self.config.symbols
            }
            for strategy in self.strategies:
                await self._process_portfolio(
                    strategy, self.portfolios[strategy.spec.strategy_id],
                    states, candles, as_of,
                    evaluation_end=(step_number == total_steps),
                )
            for symbol, snapshot in snapshots.items():
                if snapshot.features is not None:
                    self._previous_volatility[symbol] = snapshot.features.volatility.realized_15m
            if step_number % 300 == 0:
                await self.governor.adaptive_pause_if_needed()
        reports = tuple(self._report(strategy) for strategy in self.strategies)
        overlap = self._overlap()
        resource = self.governor.observe()
        telemetry = self.dataset.telemetry.model_dump(mode="json")
        completed = datetime.now(UTC)
        result_core = {
            "manifest_fingerprint": self.manifest.fingerprint,
            "reports": reports,
            "overlap": overlap,
        }
        return ResearchComparison(
            manifest=self.manifest, reports=reports, overlap=overlap,
            started_at=wall_started, completed_at=completed,
            replay_runtime_seconds=time.perf_counter() - perf_started,
            resource=resource, dataset_telemetry=telemetry,
            result_fingerprint=fingerprint(result_core),
        )

    def _benchmark(self, snapshots, as_of):
        anchors = []
        for symbol in (Symbol.BTC_USDT, Symbol.ETH_USDT):
            value = snapshots.get(symbol)
            if value is not None and value.features is not None:
                anchors.append(value)
        if not anchors:
            return None
        return BenchmarkReturns(
            as_of=as_of,
            return_5m=sum(x.features.returns.return_5m for x in anchors) / len(anchors),
            return_15m=sum(x.features.returns.return_15m for x in anchors) / len(anchors),
            return_60m=sum(x.features.returns.return_60m for x in anchors) / len(anchors),
            source_symbols=tuple(x.symbol for x in anchors),
        )

    def _market_state(self, *, symbol, as_of, snapshot, history, benchmark):
        prior = history[:-1][-20:]
        if len(prior) == 20:
            high = max(float(item.high) for item in prior)
            low = min(float(item.low) for item in prior)
            close = float(prior[-1].close)
            range_pct = (high - low) / close
        else:
            high = low = range_pct = None
        return ResearchMarketState(
            symbol=symbol, as_of=as_of, feature_snapshot=snapshot,
            benchmark=benchmark, prior_20_high=high, prior_20_low=low,
            prior_20_range_pct=range_pct,
            previous_realized_15m=self._previous_volatility.get(symbol),
        )

    async def _process_portfolio(self, strategy, portfolio, states, candles,
                                 as_of, evaluation_end):
        if portfolio.risk_day != as_of.date():
            portfolio.risk_day = as_of.date()
            portfolio.risk_day_start_equity = self._equity(portfolio, states)
            portfolio.daily_net_pnl = ZERO
        exited = set()
        for symbol, position in list(portfolio.positions.items()):
            price = Decimal(str(states[symbol].feature_snapshot.features.market_structure.current_close))
            exit_value = ((ResearchAction.CLOSE, "EVALUATION_END") if evaluation_end else
                          shared_exit_decision(
                              current_price=price, entry_price=position.entry_reference,
                              stop_price=position.stop_price, opened_at=position.opened_at,
                              as_of=as_of, partial_taken=position.partial_taken,
                              config=self.exit,
                          ))
            if exit_value is not None:
                action, reason = exit_value
                fraction = self.exit.partial_fraction if action is ResearchAction.PARTIAL_CLOSE else Decimal("1")
                self._close(portfolio, position, candles[symbol], as_of, fraction, reason)
                portfolio.action_counts[action.value] += 1
                exited.add(symbol)
        if not evaluation_end:
            for symbol in self.config.symbols:
                if symbol in portfolio.positions:
                    portfolio.action_counts[ResearchAction.HOLD.value] += 1
                    continue
                if symbol in exited:
                    continue
                state = states[symbol]
                decision = strategy.decide(state)
                portfolio.action_counts[decision.action.value] += 1
                if decision.action is ResearchAction.OPEN_LONG:
                    self._open(portfolio, strategy.spec.strategy_id, state,
                               candles[symbol], as_of, states)
        equity = self._equity(portfolio, states)
        if portfolio.positions:
            portfolio.exposure_minutes += 1
        portfolio.equity_curve.append(equity)
        portfolio.high_water_mark = max(portfolio.high_water_mark, equity)

    def _open(self, portfolio, strategy_id, state, candle, as_of, states):
        snapshot = state.feature_snapshot
        stop = initial_stop(snapshot, self.exit)
        if stop is None or snapshot.features is None:
            portfolio.rejection_count += 1
            return
        reference = Decimal(str(snapshot.features.market_structure.current_close))
        risk_state = self._risk_state(portfolio, states, as_of)
        thesis_id, assessment = self.risk.evaluate_open(
            strategy_id=strategy_id, symbol=state.symbol,
            entry_price=reference, stop_price=stop, state=risk_state,
        )
        if assessment.status is RiskDecisionStatus.REJECTED or assessment.approved_notional_rub <= ZERO:
            portfolio.rejection_count += 1
            return
        command = fingerprint({"strategy": strategy_id, "symbol": state.symbol, "as_of": as_of})
        execution = self.execution.open_execution(
            command_id=command, candle=candle, as_of=as_of,
            notional_rub=assessment.approved_notional_rub,
            converter=self.converter, thesis_id=thesis_id,
        )
        if execution.maximum_cash_required > portfolio.cash:
            portfolio.rejection_count += 1
            return
        position_id = command[:36]
        portfolio.cash -= execution.filled_notional_rub + execution.fee_rub
        portfolio.total_fees += execution.fee_rub
        portfolio.positions[state.symbol] = OpenPosition(
            position_id=position_id, thesis_id=thesis_id, symbol=state.symbol,
            opened_at=as_of, entry_reference=reference,
            entry_execution=execution.execution_price_usdt, stop_price=stop,
            original_quantity=execution.quantity, quantity=execution.quantity,
            initial_notional=execution.filled_notional_rub,
            entry_fee=execution.fee_rub, accumulated_fees=execution.fee_rub,
            spread_slippage_costs=execution.spread_cost_rub + execution.slippage_cost_rub,
            turnover=execution.filled_notional_rub,
        )
        portfolio.entry_keys.add((state.symbol, as_of))

    def _close(self, portfolio, position, candle, as_of, fraction, reason):
        state_position = PositionState(
            position_id=position.position_id, account_id=portfolio.strategy_id,
            thesis_id=position.thesis_id, symbol=position.symbol,
            opened_at=position.opened_at, average_entry_price=position.entry_execution,
            quantity=position.quantity, initial_notional=position.initial_notional,
            current_notional=position.quantity * position.entry_execution * self.config.rub_per_usdt,
            realized_pnl=position.realized_gross, fees_paid=position.accumulated_fees,
            status=PositionStatus.OPEN,
        )
        execution = self.execution.close_execution(
            command_id=fingerprint({"position": position.position_id, "as_of": as_of, "fraction": fraction}),
            candle=candle, as_of=as_of, position=state_position,
            fraction=fraction, converter=self.converter,
        )
        proceeds = execution.execution_price_usdt * execution.quantity * self.config.rub_per_usdt
        gross = (execution.execution_price_usdt - position.entry_execution) * execution.quantity * self.config.rub_per_usdt
        portfolio.cash += proceeds - execution.fee_rub
        portfolio.total_fees += execution.fee_rub
        portfolio.realized_gross += gross
        position.realized_gross += gross
        position.accumulated_fees += execution.fee_rub
        position.spread_slippage_costs += execution.spread_cost_rub + execution.slippage_cost_rub
        position.turnover += proceeds
        position.quantity -= execution.quantity
        if fraction < Decimal("1") and position.quantity > ZERO:
            position.partial_taken = True
            return
        net = position.realized_gross - position.accumulated_fees
        portfolio.daily_net_pnl += net
        block = self._block(position.opened_at)
        portfolio.trades.append(ResearchTrade(
            trade_id=fingerprint({"position": position.position_id, "closed": as_of})[:36],
            strategy_id=portfolio.strategy_id, symbol=position.symbol,
            opened_at=position.opened_at, closed_at=as_of,
            entry_price_usdt=position.entry_execution,
            exit_price_usdt=execution.execution_price_usdt,
            gross_pnl_rub=position.realized_gross,
            fees_rub=position.accumulated_fees,
            spread_slippage_costs_rub=position.spread_slippage_costs,
            net_pnl_rub=net, turnover_rub=position.turnover,
            holding_period=as_of - position.opened_at, exit_reason=reason,
            chronological_block=block,
        ))
        portfolio.positions.pop(position.symbol, None)

    def _risk_state(self, portfolio, states, as_of):
        positions = tuple(ResearchRiskPosition(
            position_id=item.position_id, thesis_id=item.thesis_id,
            symbol=item.symbol,
            notional_rub=Decimal(str(
                states[item.symbol].feature_snapshot.features.market_structure.current_close
            )) * item.quantity * self.config.rub_per_usdt,
            quantity=item.quantity,
        ) for item in portfolio.positions.values())
        equity = self._equity(portfolio, states)
        return ResearchRiskState(
            account_id=portfolio.strategy_id, as_of=as_of, equity=equity,
            cash=portfolio.cash, realized_pnl=portfolio.realized_gross,
            total_fees=portfolio.total_fees, daily_net_pnl=portfolio.daily_net_pnl,
            high_water_mark=portfolio.high_water_mark,
            risk_day_start_equity=portfolio.risk_day_start_equity,
            positions=positions,
        )

    def _equity(self, portfolio, states):
        value = portfolio.cash
        for symbol, position in portfolio.positions.items():
            features = states[symbol].feature_snapshot.features
            price = Decimal(str(features.market_structure.current_close))
            value += price * position.quantity * self.config.rub_per_usdt
        return value

    def _block(self, opened_at):
        duration = self.config.end_time - self.config.start_time
        one_third = duration / 3
        if opened_at < self.config.start_time + one_third:
            return "FIRST_THIRD"
        if opened_at < self.config.start_time + one_third * 2:
            return "MIDDLE_THIRD"
        return "LAST_THIRD"

    def _report(self, strategy):
        portfolio = self.portfolios[strategy.spec.strategy_id]
        ending = portfolio.equity_curve[-1] if portfolio.equity_curve else portfolio.starting
        metrics, by_symbol, by_block = strategy_metrics(
            starting=portfolio.starting, ending=ending, trades=portfolio.trades,
            equity_curve=portfolio.equity_curve,
            exposure_minutes=portfolio.exposure_minutes,
            duration=self.config.end_time - self.config.start_time,
            rejection_count=portfolio.rejection_count, symbols=self.config.symbols,
        )
        return StrategyResearchReport(
            strategy_id=strategy.spec.strategy_id, family=strategy.spec.family,
            config_fingerprint=strategy.spec.config_fingerprint,
            metrics=metrics, by_symbol=by_symbol,
            by_chronological_block=by_block,
            action_counts=dict(portfolio.action_counts),
            verdict=exploratory_verdict(metrics),
            warnings=("EXPLORATORY_DEVELOPMENT_SAMPLE_NOT_EDGE_PROOF",
                      "1M_BASED_FEATURES_ONLY", "HISTORICAL_DEPTH_UNAVAILABLE_CANDLE_FALLBACK"),
        )

    def _overlap(self):
        values = []
        for left, right in combinations(self.strategies, 2):
            l = self.portfolios[left.spec.strategy_id].entry_keys
            r = self.portfolios[right.spec.strategy_id].entry_keys
            union = l | r
            values.append(StrategyOverlap(
                left_strategy_id=left.spec.strategy_id,
                right_strategy_id=right.spec.strategy_id,
                left_entries=len(l), right_entries=len(r),
                exact_entry_overlap=len(l & r),
                jaccard=(Decimal(len(l & r)) / Decimal(len(union)) if union else ZERO),
            ))
        return tuple(values)
