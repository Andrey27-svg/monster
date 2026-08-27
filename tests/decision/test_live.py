from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from monster.decision.live import DecisionRuntimeState, LiveDecisionCoordinator
from monster.decision.models import DecisionExecutionResult
from monster.decision.policy import BaselineDecisionPolicy
from monster.decision.repository import InMemoryDecisionRepository
from monster.market.models import Candle, Symbol
from monster.paper.repository import InMemoryPaperRepository
from monster.runtime.models import RuntimeState
from monster.scanner.scoring import OpportunityScorer
from monster.scanner.service import ScannerService
from tests.helpers import make_candle
from tests.scanner.helpers import make_snapshot


class Source:
    def __init__(self) -> None:
        self.connected = True
        self.candle_service = SimpleNamespace(unresolved_gaps={})
        self.queue: asyncio.Queue[Candle] = asyncio.Queue()

    async def subscribe_closed_candles(self):
        while True:
            yield await self.queue.get()

    async def publish(self, candle: Candle) -> None:
        await self.queue.put(candle)


class Runtime:
    def __init__(self, state: RuntimeState) -> None:
        self.state = state

    @property
    def allows_new_risk(self) -> bool:
        return self.state is RuntimeState.LIVE


class Features:
    def __init__(self, *, usable: bool = True) -> None:
        self.usable = usable
        self.calls: list[tuple[Symbol, datetime]] = []

    async def snapshot_at(self, symbol: Symbol, as_of: datetime):
        self.calls.append((symbol, as_of))
        value = make_snapshot(symbol, fresh=self.usable)
        return value.model_copy(
            update={
                "timestamp": as_of,
                "source_candle_open_time": as_of - value.timeframe.duration,
                "source_candle_close_time": as_of,
            }
        )


class Execution:
    def __init__(
        self,
        decisions: InMemoryDecisionRepository,
        *,
        failing_symbol: Symbol | None = None,
    ) -> None:
        self.account_id = "default"
        self.policy = BaselineDecisionPolicy()
        self.risk = SimpleNamespace(status=self._risk_status)
        self.decisions = decisions
        self.failing_symbol = failing_symbol
        self.contexts = []

    async def _risk_status(self):
        return SimpleNamespace(policy_state=None)

    async def process(self, context):
        if context.symbol is self.failing_symbol:
            raise RuntimeError("isolated symbol failure")
        self.contexts.append(context)
        decision = self.policy.decide(context)
        saved = await self.decisions.save("default", decision, None)
        return DecisionExecutionResult(
            decision=decision,
            duplicate=not saved.is_new,
            audit_record=saved.record,
            execution_status="NOT_EXECUTABLE",
        )


async def coordinator(
    *,
    state: RuntimeState = RuntimeState.LIVE,
    usable: bool = True,
    failing_symbol: Symbol | None = None,
):
    source = Source()
    features = Features(usable=usable)
    decisions = InMemoryDecisionRepository()
    paper = InMemoryPaperRepository()
    await paper.ensure_account(Decimal("1000"))
    execution = Execution(decisions, failing_symbol=failing_symbol)
    value = LiveDecisionCoordinator(
        source,
        features,  # type: ignore[arg-type]
        ScannerService(OpportunityScorer()),
        execution,  # type: ignore[arg-type]
        decisions,
        paper,
        Runtime(state),  # type: ignore[arg-type]
        tuple(Symbol),
        database_ready=lambda: True,
        database_required=True,
        rub_per_usdt=Decimal("80"),
        retry_interval_seconds=0.01,
        debounce_seconds=0.001,
    )
    task = asyncio.create_task(value.run())
    await value.wait_started()
    return value, task, source, features, decisions, execution


async def stop(value: LiveDecisionCoordinator, task: asyncio.Task[None]) -> None:
    value.stop()
    await asyncio.wait_for(task, timeout=1)


async def wait_until(predicate, *, timeout: float = 1.0) -> None:
    async def polling() -> None:
        while not predicate():
            await asyncio.sleep(0.005)

    await asyncio.wait_for(polling(), timeout=timeout)


def live_candle(symbol: Symbol = Symbol.BTC_USDT) -> Candle:
    boundary = datetime.now(UTC).replace(second=0, microsecond=0)
    return make_candle(symbol, open_time=boundary - SymbolDuration.ONE_MINUTE)


class SymbolDuration:
    ONE_MINUTE = make_candle().timeframe.duration


@pytest.mark.parametrize(
    "state",
    [
        RuntimeState.STARTING,
        RuntimeState.RECONCILING,
        RuntimeState.BACKFILLING,
        RuntimeState.CATCHING_UP,
        RuntimeState.DEGRADED,
        RuntimeState.RECOVERY_REQUIRED,
    ],
)
async def test_pre_live_runtime_never_evaluates(state: RuntimeState) -> None:
    value, task, source, _, decisions, _ = await coordinator(state=state)
    await source.publish(live_candle())
    await asyncio.sleep(0.03)
    await stop(value, task)

    assert await decisions.list_decisions("default") == []
    assert value.ignored_before_live == 1


async def test_live_ready_evaluates_all_twelve_symbols_once() -> None:
    value, task, source, _, decisions, execution = await coordinator()
    candle = live_candle()
    for symbol in Symbol:
        await source.publish(candle.model_copy(update={"symbol": symbol}))
    await wait_until(lambda: value.total_evaluations == 12)
    await stop(value, task)

    assert {item.symbol for item in execution.contexts} == set(Symbol)
    assert len(await decisions.list_decisions("default")) == 12
    assert all(item.decision.action.value == "NO_ACTION" for item in await decisions.list_decisions("default"))


async def test_same_live_candle_is_durably_evaluated_only_once() -> None:
    value, task, source, _, decisions, _ = await coordinator()
    candle = live_candle()
    await source.publish(candle)
    await wait_until(lambda: value.total_evaluations == 1)
    await source.publish(candle)
    await wait_until(lambda: value.duplicate_evaluations_prevented == 1)
    await stop(value, task)

    assert value.total_evaluations == 1
    assert len(await decisions.list_decisions("default")) == 1


async def test_live_but_financial_readiness_false_creates_no_decision() -> None:
    value, task, source, _, decisions, _ = await coordinator(usable=False)
    await source.publish(live_candle())
    await asyncio.sleep(0.03)
    await stop(value, task)

    assert await decisions.list_decisions("default") == []


async def test_unresolved_gap_blocks_live_decision() -> None:
    value, task, source, _, decisions, _ = await coordinator()
    source.candle_service.unresolved_gaps[Symbol.BTC_USDT] = "critical_gap"
    await source.publish(live_candle())
    await asyncio.sleep(0.03)
    await stop(value, task)

    assert await decisions.list_decisions("default") == []


async def test_one_symbol_failure_does_not_corrupt_other_symbols() -> None:
    failed = Symbol.SOL_USDT
    value, task, source, _, decisions, _ = await coordinator(
        failing_symbol=failed
    )
    candle = live_candle()
    for symbol in (Symbol.BTC_USDT, failed, Symbol.ETH_USDT):
        await source.publish(candle.model_copy(update={"symbol": symbol}))
    await wait_until(lambda: value.total_evaluations == 2 and value.symbol_errors > 0)
    await stop(value, task)

    records = await decisions.list_decisions("default")
    assert {item.decision.symbol for item in records} == {
        Symbol.BTC_USDT,
        Symbol.ETH_USDT,
    }
    assert value.symbol_errors >= 1


async def test_decision_boundary_is_forwarded_to_every_feature_query() -> None:
    value, task, source, features, _, execution = await coordinator()
    candle = live_candle()
    await source.publish(candle)
    await wait_until(lambda: value.total_evaluations == 1)
    await stop(value, task)

    assert len(features.calls) == 12
    assert {as_of for _, as_of in features.calls} == {candle.close_time}
    assert execution.contexts[0].as_of == candle.close_time
    assert execution.contexts[0].feature_snapshot.timestamp == candle.close_time


async def test_clean_stop_finishes_coordinator_task() -> None:
    value, task, _, _, _, _ = await coordinator()
    await stop(value, task)

    status = value.status()
    assert task.done()
    assert status.running is False
    assert status.state is DecisionRuntimeState.STOPPED
    assert status.stopped_at is not None
