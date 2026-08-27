from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from monster.features.calculator import FeatureCalculator
from monster.financial.decimal_policy import (
    canonical_zero,
    normalize_accounting_quantity,
)
from monster.market.models import Candle, Symbol
from monster.paper.execution import BPS, FixedRubUsdtConverter
from monster.paper.models import (
    ZERO,
    CloseExecution,
    OpenExecution,
    PositionState,
)
from monster.paper.orderbook import FillStatus
from monster.replay.clock import SimulationClock
from monster.replay.cache import ReplaySnapshotCache
from monster.replay.models import ExecutionAssumptions, ReplayStep
from monster.replay.source import ReplayMarketDataset
from monster.scanner.service import ScannerService


class HistoricalExecutionModel(Protocol):
    @property
    def assumptions(self) -> ExecutionAssumptions: ...

    def open_execution(
        self,
        *,
        command_id: str,
        candle: Candle,
        as_of: datetime,
        notional_rub: Decimal,
        converter: FixedRubUsdtConverter,
        thesis_id: str | None,
    ) -> OpenExecution: ...

    def close_execution(
        self,
        *,
        command_id: str,
        candle: Candle,
        as_of: datetime,
        position: PositionState,
        fraction: Decimal,
        converter: FixedRubUsdtConverter,
    ) -> CloseExecution: ...


class CandleHistoricalExecutionModel:
    """Conservative OHLCV approximation, not a historical order-book reconstruction."""

    def __init__(self, assumptions: ExecutionAssumptions) -> None:
        self._assumptions = assumptions

    @property
    def assumptions(self) -> ExecutionAssumptions:
        return self._assumptions

    def _reference_price(self, candle: Candle) -> Decimal:
        return candle.open if self.assumptions.price_field == "open" else candle.close

    def open_execution(
        self,
        *,
        command_id: str,
        candle: Candle,
        as_of: datetime,
        notional_rub: Decimal,
        converter: FixedRubUsdtConverter,
        thesis_id: str | None,
    ) -> OpenExecution:
        reference = self._reference_price(candle)
        spread_rate = self.assumptions.spread_bps / BPS
        slippage_rate = self.assumptions.slippage_bps / BPS
        execution_price = reference * (Decimal("1") + spread_rate + slippage_rate)
        quantity = normalize_accounting_quantity(
            notional_rub / converter.to_rub(execution_price)
        )
        fee = notional_rub * self.assumptions.fee_bps / BPS
        market_notional = converter.to_rub(reference * quantity)
        spread_cost = market_notional * spread_rate
        slippage_cost = market_notional * slippage_rate
        return OpenExecution(
            command_id=command_id,
            symbol=candle.symbol,
            thesis_id=thesis_id,
            timestamp=as_of,
            market_price_usdt=reference,
            execution_price_usdt=execution_price,
            rub_per_usdt=converter.rub_per_usdt,
            notional_rub=notional_rub,
            quantity=quantity,
            spread_cost_rub=spread_cost,
            slippage_cost_rub=slippage_cost,
            fee_rub=fee,
            filled_notional_rub=notional_rub,
            maximum_cash_required=notional_rub + fee,
            execution_data_source="HISTORICAL_APPROX_EXECUTION",
            execution_snapshot_timestamp=candle.close_time,
            best_bid=None,
            best_ask=None,
            spread=reference * spread_rate * Decimal("2"),
            requested_quantity=quantity,
            filled_quantity=quantity,
            vwap=execution_price,
            worst_price=execution_price,
            consumed_levels=0,
            bid_ask_spread_cost_rub=spread_cost,
            depth_slippage_cost_rub=slippage_cost,
            adverse_buffer_cost_rub=ZERO,
            fill_status=FillStatus.FILLED.value,
            unfilled_quantity=ZERO,
            fallback_used=False,
        )

    def close_execution(
        self,
        *,
        command_id: str,
        candle: Candle,
        as_of: datetime,
        position: PositionState,
        fraction: Decimal,
        converter: FixedRubUsdtConverter,
    ) -> CloseExecution:
        reference = self._reference_price(candle)
        spread_rate = self.assumptions.spread_bps / BPS
        slippage_rate = self.assumptions.slippage_bps / BPS
        execution_price = reference * (Decimal("1") - spread_rate - slippage_rate)
        quantity = (
            canonical_zero(position.quantity)
            if fraction == Decimal("1")
            else normalize_accounting_quantity(position.quantity * fraction)
        )
        market_notional = converter.to_rub(reference * quantity)
        execution_notional = converter.to_rub(execution_price * quantity)
        spread_cost = market_notional * spread_rate
        slippage_cost = market_notional * slippage_rate
        return CloseExecution(
            command_id=command_id,
            position_id=position.position_id,
            timestamp=as_of,
            fraction=fraction,
            market_price_usdt=reference,
            execution_price_usdt=execution_price,
            rub_per_usdt=converter.rub_per_usdt,
            quantity=quantity,
            spread_cost_rub=spread_cost,
            slippage_cost_rub=slippage_cost,
            fee_rub=execution_notional * self.assumptions.fee_bps / BPS,
            execution_data_source="HISTORICAL_APPROX_EXECUTION",
            execution_snapshot_timestamp=candle.close_time,
            best_bid=None,
            best_ask=None,
            spread=reference * spread_rate * Decimal("2"),
            requested_quantity=quantity,
            filled_quantity=quantity,
            vwap=execution_price,
            worst_price=execution_price,
            consumed_levels=0,
            bid_ask_spread_cost_rub=spread_cost,
            depth_slippage_cost_rub=slippage_cost,
            adverse_buffer_cost_rub=ZERO,
            fill_status=FillStatus.FILLED.value,
            unfilled_quantity=ZERO,
            fallback_used=False,
        )


class ReplayParticipant(Protocol):
    async def on_step(self, step: ReplayStep) -> None: ...


class NoOpParticipant:
    async def on_step(self, step: ReplayStep) -> None:
        return None


class ReplayFailureHook(Protocol):
    async def before_step(self, next_time: datetime) -> None: ...

    async def before_execution(self, symbol: Symbol, current_time: datetime) -> None: ...


class NoOpFailureHook:
    async def before_step(self, next_time: datetime) -> None:
        return None

    async def before_execution(self, symbol: Symbol, current_time: datetime) -> None:
        return None


class ReplayEngine:
    def __init__(
        self,
        dataset: ReplayMarketDataset,
        clock: SimulationClock,
        calculator: FeatureCalculator,
        scanner: ScannerService,
        *,
        participant: ReplayParticipant | None = None,
        failure_hook: ReplayFailureHook | None = None,
        history_limit: int = 500,
        snapshot_cache: ReplaySnapshotCache | None = None,
    ) -> None:
        self.dataset = dataset
        self.clock = clock
        self._calculator = calculator
        self._scanner = scanner
        self._participant = participant or NoOpParticipant()
        self.failure_hook = failure_hook or NoOpFailureHook()
        self._history_limit = history_limit
        self._snapshot_cache = snapshot_cache
        self.last_step: ReplayStep | None = None

    def snapshot(self) -> ReplayStep:
        key = (
            self.dataset.fingerprint,
            self.dataset.config.timeframe.value,
            self.clock.current_time,
            self.dataset.config.feature_version,
            self._calculator.config_fingerprint,
            self.dataset.config.scanner_version,
            self._scanner.config_fingerprint,
            self._history_limit,
        )
        if self._snapshot_cache is not None:
            cached = self._snapshot_cache.get(key)
            if cached is not None:
                return cached
        snapshots = []
        for symbol in self.dataset.config.symbols:
            candles = self.dataset.visible_candles(
                symbol,
                as_of=self.clock.current_time,
                limit=self._history_limit,
            )
            snapshots.append(
                self._calculator.calculate(
                    candles,
                    symbol=symbol,
                    timeframe=self.dataset.config.timeframe,
                    as_of=self.clock.current_time,
                    now=self.clock.current_time,
                )
            )
        step = ReplayStep(
            step_number=self.clock.steps,
            current_time=self.clock.current_time,
            features=tuple(snapshots),
            scanner=tuple(self._scanner.scan(snapshots)),
        )
        if self._snapshot_cache is not None:
            self._snapshot_cache.record_calculations(
                features=len(snapshots), scanner=1
            )
            self._snapshot_cache.put(key, step)
        return step

    async def advance(self) -> ReplayStep:
        next_time = min(self.clock.current_time + self.clock.step, self.clock.end_time)
        await self.failure_hook.before_step(next_time)
        self.clock.advance()
        await self.dataset.prepare(
            as_of=self.clock.current_time,
            history_limit=self._history_limit,
        )
        step = self.snapshot()
        await self._participant.on_step(step)
        self.last_step = step
        return step

    async def fast(self) -> ReplayStep | None:
        while not self.clock.finished:
            await self.advance()
        return self.last_step
