from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import AsyncIterator, Callable, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from time import perf_counter
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from monster.decision.models import DecisionContext, DecisionPosition
from monster.decision.repository import DecisionRepository
from monster.decision.service import DecisionExecutionService
from monster.features.models import FeatureSnapshot, FeatureState
from monster.features.service import FeatureService
from monster.market.models import Candle, Symbol, Timeframe
from monster.paper.models import PaperAction, PositionState, PositionStatus
from monster.paper.repository import PaperRepository
from monster.runtime.models import RuntimeState
from monster.runtime.service import RuntimeLifecycleService
from monster.scanner.models import ScanResult
from monster.scanner.service import ScannerService


logger = logging.getLogger(__name__)


class ClosedCandleSource(Protocol):
    def subscribe_closed_candles(self) -> AsyncIterator[Candle]: ...

    @property
    def connected(self) -> bool: ...

    @property
    def candle_service(self): ...


class DecisionRuntimeState(StrEnum):
    ACTIVE = "ACTIVE"
    IDLE = "IDLE"
    STOPPED = "STOPPED"


class LiveDecisionStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    state: DecisionRuntimeState
    running: bool
    started_at: datetime | None = None
    stopped_at: datetime | None = None
    last_live_candle_at: datetime | None = None
    last_cycle_at: datetime | None = None
    last_evaluation_at: datetime | None = None
    total_live_closed_candles: int = Field(ge=0)
    total_evaluations: int = Field(ge=0)
    duplicate_evaluations_prevented: int = Field(ge=0)
    ignored_before_live: int = Field(ge=0)
    superseded_events: int = Field(ge=0)
    symbol_errors: int = Field(ge=0)
    pending_events: int = Field(ge=0)
    evaluations_per_minute: float = Field(ge=0)
    last_cycle_latency_ms: float | None = Field(default=None, ge=0)
    max_cycle_latency_ms: float = Field(ge=0)
    evaluated_symbols: dict[str, int]
    last_error: str | None = None


class LiveDecisionCoordinator:
    """Event-driven bridge from accepted live 1m closes to the existing engine.

    The source is intentionally the observer's post-persistence live channel.
    Historical REST recovery never publishes into that channel. Every financial
    evaluation is additionally gated by durable runtime and analytical readiness.
    """

    def __init__(
        self,
        source: ClosedCandleSource,
        features: FeatureService,
        scanner: ScannerService,
        execution: DecisionExecutionService,
        decisions: DecisionRepository,
        paper: PaperRepository,
        runtime: RuntimeLifecycleService,
        symbols: Sequence[Symbol],
        *,
        database_ready: Callable[[], bool],
        database_required: bool,
        rub_per_usdt: Decimal,
        retry_interval_seconds: float = 1.0,
        debounce_seconds: float = 0.15,
    ) -> None:
        self.source = source
        self.features = features
        self.scanner = scanner
        self.execution = execution
        self.decisions = decisions
        self.paper = paper
        self.runtime = runtime
        self.symbols = tuple(symbols)
        self.database_ready = database_ready
        self.database_required = database_required
        self.rub_per_usdt = rub_per_usdt
        self.retry_interval_seconds = retry_interval_seconds
        self.debounce_seconds = debounce_seconds

        self.running = False
        self.started_at: datetime | None = None
        self.stopped_at: datetime | None = None
        self.last_live_candle_at: datetime | None = None
        self.last_cycle_at: datetime | None = None
        self.last_evaluation_at: datetime | None = None
        self.total_live_closed_candles = 0
        self.total_evaluations = 0
        self.duplicate_evaluations_prevented = 0
        self.ignored_before_live = 0
        self.superseded_events = 0
        self.symbol_errors = 0
        self.last_cycle_latency_ms: float | None = None
        self.max_cycle_latency_ms = 0.0
        self.last_error: str | None = None
        self.evaluated_symbols = {symbol.value: 0 for symbol in self.symbols}

        self._queue: asyncio.Queue[Candle] = asyncio.Queue(maxsize=256)
        self._pending: dict[Symbol, Candle] = {}
        self._stop = asyncio.Event()
        self._started = asyncio.Event()
        self._evaluation_times: deque[datetime] = deque()

    async def wait_started(self) -> None:
        await self._started.wait()

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        if self.running:
            raise RuntimeError("live decision coordinator already running")
        self.running = True
        self.started_at = datetime.now(UTC)
        self.stopped_at = None
        pump = asyncio.create_task(self._pump(), name="live-decision-candle-pump")
        await asyncio.sleep(0)
        self._started.set()
        try:
            while not self._stop.is_set():
                candle = await self._wait_for_event()
                if candle is not None:
                    self._accept(candle)
                    await self._debounce()
                if self._pending:
                    await self._evaluate_pending()
        finally:
            pump.cancel()
            try:
                await pump
            except asyncio.CancelledError:
                pass
            self.running = False
            self.stopped_at = datetime.now(UTC)

    async def _pump(self) -> None:
        async for candle in self.source.subscribe_closed_candles():
            if self._stop.is_set():
                return
            await self._queue.put(candle)

    async def _wait_for_event(self) -> Candle | None:
        event_task = asyncio.create_task(self._queue.get())
        stop_task = asyncio.create_task(self._stop.wait())
        timeout = self.retry_interval_seconds if self._pending else None
        done, pending = await asyncio.wait(
            {event_task, stop_task},
            timeout=timeout,
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        for task in pending:
            try:
                await task
            except asyncio.CancelledError:
                pass
        if stop_task in done and stop_task.result():
            return None
        if event_task in done:
            return event_task.result()
        return None

    async def _debounce(self) -> None:
        while not self._stop.is_set():
            try:
                candle = await asyncio.wait_for(
                    self._queue.get(), timeout=self.debounce_seconds
                )
            except TimeoutError:
                return
            self._accept(candle)

    def _accept(self, candle: Candle) -> None:
        self.total_live_closed_candles += 1
        self.last_live_candle_at = datetime.now(UTC)
        if (
            not candle.is_closed
            or candle.timeframe is not Timeframe.ONE_MINUTE
            or candle.symbol not in self.symbols
        ):
            return
        # The candle must be observed after recovery, not merely evaluated later.
        if self.runtime.state is not RuntimeState.LIVE or not self.runtime.allows_new_risk:
            self.ignored_before_live += 1
            return
        current = self._pending.get(candle.symbol)
        if current is None or candle.close_time >= current.close_time:
            self._pending[candle.symbol] = candle

    async def _evaluate_pending(self) -> None:
        prepared: dict[
            datetime,
            tuple[dict[Symbol, FeatureSnapshot], dict[Symbol, ScanResult]] | None,
        ] = {}
        for symbol, candle in sorted(
            tuple(self._pending.items()),
            key=lambda item: (item[1].close_time, item[0].value),
        ):
            if self._stop.is_set():
                return
            started = perf_counter()
            try:
                if candle.close_time not in prepared:
                    prepared[candle.close_time] = await self._prepare(
                        candle.close_time
                    )
                completed = await self._evaluate(
                    symbol, candle, prepared[candle.close_time]
                )
                if completed:
                    self._pending.pop(symbol, None)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.symbol_errors += 1
                self.last_error = f"{symbol.value}:{type(exc).__name__}:{exc}"[:500]
                logger.exception(
                    "Live Decision evaluation failed",
                    extra={
                        "symbol": symbol.value,
                        "decision_timestamp": candle.close_time.isoformat(),
                    },
                )
            finally:
                latency = (perf_counter() - started) * 1000
                self.last_cycle_latency_ms = latency
                self.max_cycle_latency_ms = max(self.max_cycle_latency_ms, latency)
                self.last_cycle_at = datetime.now(UTC)

    def _financially_ready(self) -> bool:
        return (
            self.runtime.state is RuntimeState.LIVE
            and self.runtime.allows_new_risk
            and (not self.database_required or self.database_ready())
            and self.source.connected
            and not self.source.candle_service.unresolved_gaps
        )

    async def _prepare(
        self, boundary: datetime
    ) -> tuple[dict[Symbol, FeatureSnapshot], dict[Symbol, ScanResult]] | None:
        if not self._financially_ready():
            return None
        snapshots = tuple(
            await asyncio.gather(
                *(
                    self.features.snapshot_at(item, boundary)
                    for item in self.symbols
                )
            )
        )
        if not all(self._usable(snapshot, boundary) for snapshot in snapshots):
            return None
        by_symbol = {snapshot.symbol: snapshot for snapshot in snapshots}
        scans = self.scanner.scan(snapshots)
        return by_symbol, {item.symbol: item for item in scans}

    async def _evaluate(
        self,
        symbol: Symbol,
        candle: Candle,
        prepared: tuple[
            dict[Symbol, FeatureSnapshot], dict[Symbol, ScanResult]
        ]
        | None,
    ) -> bool:
        if prepared is None:
            return False
        by_symbol, scan_by_symbol = prepared
        snapshot = by_symbol[symbol]
        if snapshot.source_candle_close_time != candle.close_time:
            if (
                snapshot.source_candle_close_time is not None
                and snapshot.source_candle_close_time > candle.close_time
            ):
                self.superseded_events += 1
                return True
            return False

        existing = await self.decisions.get_for_evaluation(
            self.execution.account_id,
            symbol.value,
            candle.close_time,
            self.execution.policy.config.version,
        )
        if existing is not None:
            self.duplicate_evaluations_prevented += 1
            return True

        scan = scan_by_symbol[symbol]
        position, equity = await self._position_and_equity(
            symbol, candle.close_time, by_symbol
        )
        thesis = (
            await self.decisions.get_thesis(
                self.execution.account_id, position.thesis_id
            )
            if position is not None and position.thesis_id is not None
            else None
        )
        risk_status = await self.execution.risk.status()
        if not self._financially_ready():
            return False
        assert snapshot.features is not None
        outcome = await self.execution.process(
            DecisionContext(
                symbol=symbol,
                as_of=candle.close_time,
                current_price=Decimal(
                    str(snapshot.features.market_structure.current_close)
                ),
                feature_snapshot=snapshot,
                scan_result=scan,
                position=position,
                thesis=thesis,
                account_equity_rub=equity,
                risk_policy_state=risk_status.policy_state,
                market_is_fresh=snapshot.data_quality.is_fresh,
                market_age_seconds=snapshot.data_quality.age_seconds,
                freshness_issues=snapshot.data_quality.issues,
                evaluation_end=False,
            )
        )
        now = datetime.now(UTC)
        self.total_evaluations += 1
        self.evaluated_symbols[symbol.value] += 1
        self.last_evaluation_at = now
        self._evaluation_times.append(now)
        self._trim_rates(now)
        if outcome.duplicate:
            self.duplicate_evaluations_prevented += 1
        logger.info(
            "Live Decision evaluated",
            extra={
                "symbol": symbol.value,
                "decision_id": outcome.decision.decision_id,
                "decision_timestamp": candle.close_time.isoformat(),
                "action": outcome.decision.action.value,
                "execution_status": outcome.execution_status,
                "duplicate": outcome.duplicate,
                "provenance": "LIVE_OBSERVED",
            },
        )
        return True

    @staticmethod
    def _usable(snapshot: FeatureSnapshot, boundary: datetime) -> bool:
        return (
            snapshot.timestamp is not None
            and snapshot.timestamp <= boundary
            and snapshot.source_candle_close_time is not None
            and snapshot.source_candle_close_time <= boundary
            and snapshot.data_quality.state is FeatureState.READY
            and snapshot.data_quality.is_fresh
            and snapshot.data_quality.closed_candles_only
            and snapshot.features is not None
        )

    async def _position_and_equity(
        self,
        symbol: Symbol,
        as_of: datetime,
        snapshots: dict[Symbol, FeatureSnapshot],
    ) -> tuple[DecisionPosition | None, Decimal]:
        account = await self.paper.get_account()
        positions = await self.paper.list_positions()
        open_positions = [item for item in positions if item.status is PositionStatus.OPEN]
        equity = account.cash_balance + account.reserved_balance
        for item in open_positions:
            item_snapshot = snapshots.get(item.symbol)
            if item_snapshot is None or item_snapshot.features is None:
                raise ValueError("open position is outside the decision universe")
            price = Decimal(
                str(item_snapshot.features.market_structure.current_close)
            )
            equity += price * item.quantity * self.rub_per_usdt

        candidates: list[PositionState] = [
            item for item in open_positions if item.symbol is symbol
        ]
        if not candidates:
            return None, equity
        position = sorted(candidates, key=lambda item: (item.opened_at, item.position_id))[0]
        if position.opened_at > as_of:
            raise ValueError("position was opened after the decision boundary")
        snapshot = snapshots[symbol]
        assert snapshot.features is not None
        price = Decimal(str(snapshot.features.market_structure.current_close))
        fills = await self.paper.list_fills()
        partial_taken = any(
            fill.position_id == position.position_id
            and fill.action is PaperAction.PARTIAL_CLOSE
            and fill.filled_quantity is not None
            and fill.filled_quantity > Decimal("0")
            for fill in fills
        )
        return (
            DecisionPosition(
                position_id=position.position_id,
                thesis_id=position.thesis_id,
                symbol=position.symbol,
                opened_at=position.opened_at,
                entry_price=position.average_entry_price,
                quantity=position.quantity,
                current_notional_rub=price * position.quantity * self.rub_per_usdt,
                unrealized_pnl_rub=(
                    (price - position.average_entry_price)
                    * position.quantity
                    * self.rub_per_usdt
                ),
                age=as_of - position.opened_at,
                partial_exit_taken=partial_taken,
            ),
            equity,
        )

    def _trim_rates(self, now: datetime) -> None:
        cutoff = now - timedelta(minutes=1)
        while self._evaluation_times and self._evaluation_times[0] < cutoff:
            self._evaluation_times.popleft()

    def status(self, *, now: datetime | None = None) -> LiveDecisionStatus:
        current = (now or datetime.now(UTC)).astimezone(UTC)
        self._trim_rates(current)
        state = (
            DecisionRuntimeState.STOPPED
            if not self.running
            else DecisionRuntimeState.ACTIVE
            if self.last_evaluation_at is not None
            and current - self.last_evaluation_at <= timedelta(minutes=2)
            else DecisionRuntimeState.IDLE
        )
        return LiveDecisionStatus(
            state=state,
            running=self.running,
            started_at=self.started_at,
            stopped_at=self.stopped_at,
            last_live_candle_at=self.last_live_candle_at,
            last_cycle_at=self.last_cycle_at,
            last_evaluation_at=self.last_evaluation_at,
            total_live_closed_candles=self.total_live_closed_candles,
            total_evaluations=self.total_evaluations,
            duplicate_evaluations_prevented=self.duplicate_evaluations_prevented,
            ignored_before_live=self.ignored_before_live,
            superseded_events=self.superseded_events,
            symbol_errors=self.symbol_errors,
            pending_events=len(self._pending),
            evaluations_per_minute=float(len(self._evaluation_times)),
            last_cycle_latency_ms=self.last_cycle_latency_ms,
            max_cycle_latency_ms=self.max_cycle_latency_ms,
            evaluated_symbols=dict(self.evaluated_symbols),
            last_error=self.last_error,
        )
