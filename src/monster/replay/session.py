from __future__ import annotations

import time
import hashlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Protocol
from uuid import NAMESPACE_URL, uuid4, uuid5

from monster.features.calculator import FeatureCalculator
from monster.market.models import Symbol
from monster.paper.errors import PaperValidationError, PositionNotFoundError
from monster.paper.execution import FixedRubUsdtConverter
from monster.paper.models import (
    ZERO,
    ClosePaperOrder,
    OpenPaperOrder,
    PaperFill,
    PositionState,
    PositionStatus,
)
from monster.paper.repository import InMemoryPaperRepository, PaperRepository
from monster.replay.clock import SimulationClock
from monster.replay.cache import ReplaySnapshotCache
from monster.replay.engine import (
    CandleHistoricalExecutionModel,
    HistoricalExecutionModel,
    NoOpFailureHook,
    ReplayEngine,
    ReplayFailureHook,
    ReplayParticipant,
)
from monster.replay.metrics import calculate_replay_metrics
from monster.replay.models import (
    ReplayAccountSnapshot,
    ReplayConfig,
    ReplayResult,
    ReplaySessionState,
    ReplayStatus,
    ReplayStep,
)
from monster.replay.source import HistoricalMarketDataSource, ReplayMarketDataset
from monster.scanner.service import ScannerService


class ReplaySessionStore(Protocol):
    async def save(self, state: ReplaySessionState) -> None: ...

    async def get(self, replay_session_id: str) -> ReplaySessionState | None: ...


class InMemoryReplaySessionStore:
    def __init__(self) -> None:
        self._states: dict[str, ReplaySessionState] = {}

    async def save(self, state: ReplaySessionState) -> None:
        self._states[state.replay_session_id] = state

    async def get(self, replay_session_id: str) -> ReplaySessionState | None:
        return self._states.get(replay_session_id)


class DeterministicIdFactory:
    def __init__(self, seed: int) -> None:
        self._seed = seed
        self._counter = 0

    def __call__(self) -> str:
        value = uuid5(NAMESPACE_URL, f"monster-replay:{self._seed}:{self._counter}")
        self._counter += 1
        return str(value)


class ReplaySession:
    def __init__(
        self,
        *,
        replay_session_id: str,
        config: ReplayConfig,
        dataset: ReplayMarketDataset,
        engine: ReplayEngine,
        repository: PaperRepository,
        execution_model: HistoricalExecutionModel,
        store: ReplaySessionStore,
        created_at: datetime,
        wall_time_provider: Callable[[], datetime],
        retain_equity_curve: bool = True,
        equity_observer: Callable[[Decimal], None] | None = None,
    ) -> None:
        self.replay_session_id = replay_session_id
        self.config = config
        self.dataset = dataset
        self.engine = engine
        self.repository = repository
        self.execution_model = execution_model
        self.store = store
        self.created_at = created_at.astimezone(UTC)
        self._wall_time_provider = wall_time_provider
        self._retain_equity_curve = retain_equity_curve
        self._equity_observer = equity_observer
        self.status = ReplayStatus.CREATED
        self.completed_at: datetime | None = None
        self._converter = FixedRubUsdtConverter(config.rub_per_usdt)
        self._equity_curve: list[Decimal] = []
        self._exposure_time = timedelta(0)
        self._runtime_seconds = 0.0
        self._top_scanner_observations = []
        self._account_cache = None
        self._positions_cache: dict[str, PositionState] = {}

    @classmethod
    async def create(
        cls,
        *,
        config: ReplayConfig,
        source: HistoricalMarketDataSource,
        calculator: FeatureCalculator,
        scanner: ScannerService,
        replay_session_id: str | None = None,
        repository: PaperRepository | None = None,
        execution_model: HistoricalExecutionModel | None = None,
        store: ReplaySessionStore | None = None,
        participant: ReplayParticipant | None = None,
        failure_hook: ReplayFailureHook | None = None,
        created_at: datetime | None = None,
        wall_time_provider: Callable[[], datetime] | None = None,
        retain_equity_curve: bool = True,
        equity_observer: Callable[[Decimal], None] | None = None,
        snapshot_cache: ReplaySnapshotCache | None = None,
        resume_state: ReplaySessionState | None = None,
        initial_exposure_time: timedelta = timedelta(0),
    ) -> "ReplaySession":
        session_id = replay_session_id or str(uuid4())
        session_store = store or InMemoryReplaySessionStore()
        existing_state = await session_store.get(session_id)
        if existing_state is not None and resume_state is None:
            raise PaperValidationError("replay_session_id already exists")
        if resume_state is not None and existing_state is None:
            raise PaperValidationError("replay resume state is not persisted")
        if resume_state is not None and existing_state != resume_state:
            raise PaperValidationError("replay resume state mismatch")
        dataset = await source.load(config)
        if (
            resume_state is not None
            and resume_state.dataset_fingerprint != dataset.fingerprint
        ):
            raise PaperValidationError("replay resume dataset fingerprint mismatch")
        clock = SimulationClock(
            start_time=config.start_time,
            end_time=config.end_time,
            step=config.step,
            playback_speed=config.playback_speed,
        )
        if resume_state is not None:
            if resume_state.config != config:
                raise PaperValidationError("replay resume config mismatch")
            clock.restore(
                current_time=resume_state.current_time,
                steps=resume_state.steps_completed,
            )
        repo = repository or InMemoryPaperRepository(
            account_id=session_id,
            id_factory=DeterministicIdFactory(config.seed),
            time_provider=lambda: clock.current_time,
        )
        engine = ReplayEngine(
            dataset,
            clock,
            calculator,
            scanner,
            participant=participant,
            failure_hook=failure_hook or NoOpFailureHook(),
            history_limit=config.warmup_candles,
            snapshot_cache=snapshot_cache,
        )
        await dataset.prepare(
            as_of=clock.current_time,
            history_limit=config.warmup_candles,
        )
        wall_time = wall_time_provider or (lambda: datetime.now(UTC))
        session = cls(
            replay_session_id=session_id,
            config=config,
            dataset=dataset,
            engine=engine,
            repository=repo,
            execution_model=execution_model or CandleHistoricalExecutionModel(config.execution),
            store=session_store,
            created_at=created_at or wall_time(),
            wall_time_provider=wall_time,
            retain_equity_curve=retain_equity_curve,
            equity_observer=equity_observer,
        )
        session._exposure_time = initial_exposure_time
        await session.initialize(resuming=resume_state is not None)
        return session

    async def initialize(self, *, resuming: bool = False) -> None:
        self._account_cache = await self.repository.ensure_account(
            self.config.starting_balance_rub
        )
        self._positions_cache = {
            position.position_id: position
            for position in await self.repository.list_positions()
        }
        self.status = ReplayStatus.RUNNING
        account = await self.account()
        if not resuming:
            self._observe_equity(account.equity)
        await self._persist()

    @property
    def current_time(self) -> datetime:
        return self.engine.clock.current_time

    @property
    def equity_curve(self) -> tuple[Decimal, ...]:
        """Immutable replay observations for reporting; strategies cannot mutate them."""
        return tuple(self._equity_curve)

    @property
    def exposure_time(self) -> timedelta:
        return self._exposure_time

    def features(self):
        return self.engine.snapshot().features

    def scanner(self):
        return self.engine.snapshot().scanner

    async def positions(self) -> list[PositionState]:
        return sorted(self._positions_cache.values(), key=lambda item: item.opened_at)

    def current_price(self, symbol: Symbol) -> Decimal:
        candle = self._current_candle(symbol)
        return candle.open if self.config.execution.price_field == "open" else candle.close

    async def advance(
        self, *, persist: bool = True, finalize: bool = True
    ) -> ReplayStep:
        self._ensure_running()
        open_before = any(
            position.status is PositionStatus.OPEN
            for position in self._positions_cache.values()
        )
        started = time.perf_counter()
        step = await self.engine.advance()
        self._top_scanner_observations.extend(
            result for result in step.scanner if result.score is not None
        )
        self._top_scanner_observations = sorted(
            self._top_scanner_observations,
            key=lambda result: (-float(result.score or 0), result.symbol.value),
        )[:10]
        self._runtime_seconds += time.perf_counter() - started
        if open_before:
            self._exposure_time += self.config.step
        self._observe_equity((await self.account()).equity)
        if self.engine.clock.finished and finalize:
            self.status = ReplayStatus.COMPLETED
            self.completed_at = self._wall_time_provider().astimezone(UTC)
        if persist:
            await self._persist()
        return step

    async def complete(self) -> None:
        if not self.engine.clock.finished:
            raise PaperValidationError("replay cannot complete before end_time")
        if self.status is ReplayStatus.COMPLETED:
            return
        self.status = ReplayStatus.COMPLETED
        self.completed_at = self._wall_time_provider().astimezone(UTC)
        await self._persist()

    async def persist(self) -> None:
        await self._persist()

    async def fast(self) -> ReplayResult:
        while not self.engine.clock.finished:
            await self.advance(persist=False)
        await self._persist()
        return await self.result()

    async def open_long(self, order: OpenPaperOrder) -> PaperFill:
        storage_command_id = self._storage_command_id(order.command_id)
        existing = await self.repository.get_fill(storage_command_id)
        if existing is not None:
            return existing
        self._ensure_running()
        candle = self._current_candle(order.symbol)
        await self.engine.failure_hook.before_execution(order.symbol, self.current_time)
        execution = self.execution_model.open_execution(
            command_id=storage_command_id,
            candle=candle,
            as_of=self.current_time,
            notional_rub=order.notional_rub,
            converter=self._converter,
            thesis_id=order.thesis_id,
        )
        fill = await self.repository.execute_open(execution)
        await self._refresh_account_state()
        self._observe_equity((await self.account()).equity)
        return fill

    async def close(self, order: ClosePaperOrder) -> PaperFill:
        storage_command_id = self._storage_command_id(order.command_id)
        existing = await self.repository.get_fill(storage_command_id)
        if existing is not None:
            return existing
        self._ensure_running()
        position = self._positions_cache.get(order.position_id)
        if position is None or position.status is not PositionStatus.OPEN:
            raise PositionNotFoundError("open replay position not found")
        candle = self._current_candle(position.symbol)
        await self.engine.failure_hook.before_execution(position.symbol, self.current_time)
        execution = self.execution_model.close_execution(
            command_id=storage_command_id,
            candle=candle,
            as_of=self.current_time,
            position=position,
            fraction=order.fraction,
            converter=self._converter,
        )
        fill = await self.repository.execute_close(execution)
        await self._refresh_account_state()
        self._observe_equity((await self.account()).equity)
        return fill

    async def fill_for_decision(self, decision_id: str) -> PaperFill | None:
        return await self.repository.get_fill(self._storage_command_id(decision_id))

    async def account(self) -> ReplayAccountSnapshot:
        if self._account_cache is None:
            raise PaperValidationError("replay account is not initialized")
        account = self._account_cache
        positions = list(self._positions_cache.values())
        open_positions = [p for p in positions if p.status is PositionStatus.OPEN]
        current_value = ZERO
        remaining_basis = ZERO
        for position in open_positions:
            candle = self._current_candle(position.symbol)
            price = candle.open if self.config.execution.price_field == "open" else candle.close
            current_value += self._converter.to_rub(price * position.quantity)
            remaining_basis += self._converter.to_rub(
                position.average_entry_price * position.quantity
            )
        unrealized = current_value - remaining_basis
        return ReplayAccountSnapshot(
            account_id=account.account_id,
            starting_balance=account.starting_balance,
            cash_balance=account.cash_balance,
            equity=account.cash_balance + current_value,
            realized_pnl=account.realized_pnl,
            unrealized_pnl=unrealized,
            total_fees=account.total_fees,
            open_positions=len(open_positions),
            closed_positions=sum(p.status is PositionStatus.CLOSED for p in positions),
        )

    async def metrics(self):
        account = await self.account()
        return calculate_replay_metrics(
            starting_equity=self.config.starting_balance_rub,
            ending_equity=account.equity,
            fees=account.total_fees,
            fills=await self.repository.list_fills(),
            equity_curve=self._equity_curve,
            exposure_time=self._exposure_time,
        )

    async def result(self) -> ReplayResult:
        return ReplayResult(
            session=self.state(),
            integrity=self.dataset.integrity,
            account=await self.account(),
            metrics=await self.metrics(),
            last_step=self.engine.last_step,
            top_scanner_observations=tuple(self._top_scanner_observations),
            simulation_runtime_seconds=self._runtime_seconds,
        )

    def state(self) -> ReplaySessionState:
        return ReplaySessionState(
            replay_session_id=self.replay_session_id,
            status=self.status,
            config=self.config,
            dataset_fingerprint=self.dataset.fingerprint,
            current_time=self.current_time,
            steps_completed=self.engine.clock.steps,
            created_at=self.created_at,
            completed_at=self.completed_at,
        )

    async def _persist(self) -> None:
        await self.store.save(self.state())

    async def _refresh_account_state(self) -> None:
        self._account_cache = await self.repository.get_account()
        self._positions_cache = {
            position.position_id: position
            for position in await self.repository.list_positions()
        }

    def _observe_equity(self, equity: Decimal) -> None:
        if self._retain_equity_curve:
            self._equity_curve.append(equity)
        if self._equity_observer is not None:
            self._equity_observer(equity)

    def _storage_command_id(self, command_id: str) -> str:
        digest = hashlib.sha256(command_id.encode("utf-8")).hexdigest()[:32]
        return f"replay:{self.replay_session_id}:{digest}"

    def _ensure_running(self) -> None:
        if self.status is not ReplayStatus.RUNNING:
            raise PaperValidationError("completed replay session is read-only")

    def _current_candle(self, symbol: Symbol):
        if symbol not in self.config.symbols:
            raise PaperValidationError("symbol is not part of replay dataset")
        candle = self.dataset.latest_visible(symbol, as_of=self.current_time)
        if candle is None:
            raise PaperValidationError("no historical candle is available at simulation time")
        if candle.close_time > self.current_time:
            raise PaperValidationError("future historical candle is inaccessible")
        return candle
