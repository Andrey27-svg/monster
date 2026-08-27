from __future__ import annotations

import asyncio
import json
from contextlib import suppress
from datetime import UTC, datetime, timedelta

import pytest

import monster.market.binance as binance_module
import monster.market.bybit as bybit_module
from monster.api.app import _financial_background_allowed, _public_market_tasks_allowed
from monster.market.binance import BinanceMarketDataProvider
from monster.market.bybit import BybitMarketDataProvider
from monster.market.live import MultiExchangeLiveCoordinator
from monster.market.models import Symbol
from monster.market.websocket_runtime import (
    WebSocketLivenessState,
    WebSocketRuntimeDiagnostics,
)
from monster.runtime.models import RuntimeState


class FakeWebSocket:
    def __init__(self, messages: list[str] | None = None) -> None:
        self.messages = list(messages or [])
        self.sent: list[dict[str, object]] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.messages:
            return self.messages.pop(0)
        raise StopAsyncIteration

    async def send(self, value: str) -> None:
        self.sent.append(json.loads(value))


class FailedHandshake(FakeWebSocket):
    async def __aenter__(self):
        raise OSError("diagnostic handshake failure")


def binance_trade() -> str:
    return json.dumps(
        {
            "stream": "btcusdt@trade",
            "data": {
                "e": "trade",
                "s": "BTCUSDT",
                "t": 42,
                "p": "100",
                "q": "0.1",
                "T": 1786276799000,
            },
        }
    )


def bybit_trade() -> str:
    return json.dumps(
        {
            "topic": "publicTrade.BTCUSDT",
            "ts": 1786276799000,
            "data": [
                {
                    "T": 1786276799000,
                    "s": "BTCUSDT",
                    "S": "Buy",
                    "v": "0.1",
                    "p": "100",
                    "i": "abc-42",
                }
            ],
        }
    )


def diagnostics(*, grace: float = 5) -> WebSocketRuntimeDiagnostics:
    return WebSocketRuntimeDiagnostics(
        provider="test",
        endpoint="wss://example.test/public",
        endpoint_category="public_test",
        startup_grace_seconds=grace,
    )


def test_task_created_is_recorded() -> None:
    value = diagnostics()
    value.mark_task_created()
    assert value.snapshot()["task_created"] is True
    assert value.task_create_count == 1


def test_task_started_is_recorded_and_implies_created() -> None:
    value = diagnostics()
    value.mark_task_started()
    assert value.snapshot()["task_started"] is True
    assert value.task_create_count == 1


def test_start_not_attempted_after_grace() -> None:
    value = diagnostics(grace=1)
    at = value.expected_since + timedelta(seconds=2)
    assert value.liveness_state(as_of=at) is WebSocketLivenessState.START_NOT_ATTEMPTED


def test_created_but_not_running_is_distinct() -> None:
    value = diagnostics(grace=0)
    value.mark_task_created()
    assert value.liveness_state() is WebSocketLivenessState.TASK_NOT_RUNNING


def test_initial_connect_failure_is_visible() -> None:
    value = diagnostics()
    value.mark_task_started()
    value.mark_connect_attempt()
    value.mark_failure(OSError("boom"), stage="handshake", connected=False)
    snapshot = value.snapshot()
    assert snapshot["handshake_failures"] == 1
    assert snapshot["last_error"]["exception_type"] == "OSError"
    assert snapshot["last_error"]["stage"] == "handshake"


def test_reconnect_schedule_is_visible() -> None:
    value = diagnostics()
    value.mark_task_started()
    value.mark_connect_attempt()
    value.mark_failure(OSError("boom"), stage="handshake", connected=False)
    value.mark_reconnect_scheduled(2)
    assert value.reconnect_attempts == 1
    assert value.next_reconnect_at is not None


def test_successful_connection_has_separate_counter() -> None:
    value = diagnostics()
    value.mark_task_started()
    value.mark_connect_attempt()
    value.mark_connected()
    assert value.connect_attempts == value.successful_connections == 1
    assert value.liveness_state() is WebSocketLivenessState.CONNECTED


def test_first_message_timestamp_is_sticky() -> None:
    value = diagnostics()
    value.mark_first_message()
    first = value.first_message_at
    value.mark_first_message()
    assert value.first_message_at == first


def test_disconnect_after_connection_is_reconnecting() -> None:
    value = diagnostics()
    value.mark_task_started()
    value.mark_connect_attempt()
    value.mark_connected()
    value.mark_failure(ConnectionError("closed"), stage="stream", connected=True)
    value.mark_reconnect_scheduled(1)
    assert value.disconnects == 1
    assert value.liveness_state() is WebSocketLivenessState.RECONNECTING


def test_sanitized_error_is_bounded_and_single_line() -> None:
    value = diagnostics()
    value.mark_failure(ValueError("line1\n" + "x" * 700), stage="stream", connected=False)
    assert "\n" not in (value.last_error_message or "")
    assert len(value.last_error_message or "") == 500


def test_binance_endpoint_is_public_combined_stream() -> None:
    provider = BinanceMarketDataProvider("wss://data-stream.binance.vision/stream")
    url = provider._stream_url((Symbol.BTC_USDT, Symbol.ETH_USDT))
    assert url.startswith("wss://data-stream.binance.vision/stream?streams=")
    assert "btcusdt@trade/btcusdt@kline_1m" in url
    assert provider.websocket_diagnostics.endpoint_category == "public_spot_combined_stream"


def test_bybit_endpoint_and_subscription_are_public_spot() -> None:
    provider = BybitMarketDataProvider()
    assert provider.websocket_diagnostics.endpoint == "wss://stream.bybit.com/v5/public/spot"
    assert provider._topics(Symbol.BTC_USDT) == (
        "publicTrade.BTCUSDT",
        "kline.1.BTCUSDT",
        "orderbook.50.BTCUSDT",
    )


def test_websocket_proxy_policy_is_explicitly_reported() -> None:
    assert diagnostics().snapshot()["proxy_policy"] == "websockets_environment_default"


def test_recovery_required_does_not_gate_public_market_tasks() -> None:
    assert _public_market_tasks_allowed(
        enabled=True, runtime_state=RuntimeState.RECOVERY_REQUIRED
    )


def test_live_is_not_required_for_public_market_tasks() -> None:
    states = (RuntimeState.STARTING, RuntimeState.RECONCILING, RuntimeState.CATCHING_UP)
    assert all(
        _public_market_tasks_allowed(enabled=True, runtime_state=state)
        for state in states
    )


def test_financial_background_remains_fail_closed_in_recovery() -> None:
    assert not _financial_background_allowed(RuntimeState.RECOVERY_REQUIRED)
    assert not _financial_background_allowed(RuntimeState.RECOVERY_BLOCKED_RESOURCE)
    assert _financial_background_allowed(RuntimeState.LIVE)


async def test_binance_startup_task_runs_and_receives_first_message(monkeypatch) -> None:
    socket = FakeWebSocket([binance_trade()])
    observed: dict[str, object] = {}

    def connect(*_args, **kwargs):
        observed.update(kwargs)
        return socket

    monkeypatch.setattr(binance_module, "connect", connect)
    provider = BinanceMarketDataProvider("wss://example.test/stream")
    stream = provider.stream((Symbol.BTC_USDT,))
    event = await anext(stream)
    assert event.trade_id == 42
    assert provider.websocket_diagnostics.task_running is True
    assert provider.websocket_diagnostics.first_message_at is not None
    assert observed == {"ping_interval": 20, "ping_timeout": 60}
    await stream.aclose()


async def test_binance_initial_failure_schedules_reconnect(monkeypatch) -> None:
    monkeypatch.setattr(
        binance_module, "connect", lambda *_args, **_kwargs: FailedHandshake()
    )
    provider = BinanceMarketDataProvider(
        "wss://example.test/stream", reconnect_initial_seconds=60
    )
    stream = provider.stream((Symbol.BTC_USDT,))
    task = asyncio.create_task(anext(stream))
    while provider.reconnect_count == 0:
        await asyncio.sleep(0)
    assert provider.websocket_diagnostics.connect_attempts == 1
    assert provider.websocket_diagnostics.handshake_failures == 1
    assert provider.websocket_diagnostics.reconnect_attempts == 1
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


async def test_binance_successful_reconnect(monkeypatch) -> None:
    sockets = iter((FailedHandshake(), FakeWebSocket([binance_trade()])))
    monkeypatch.setattr(binance_module, "connect", lambda *_args, **_kwargs: next(sockets))
    provider = BinanceMarketDataProvider(
        "wss://example.test/stream", reconnect_initial_seconds=0
    )
    stream = provider.stream((Symbol.BTC_USDT,))
    event = await anext(stream)
    assert event.trade_id == 42
    assert provider.websocket_diagnostics.connect_attempts == 2
    assert provider.websocket_diagnostics.successful_connections == 1
    assert provider.reconnect_count == 1
    assert provider.websocket_diagnostics.task_create_count == 1
    await stream.aclose()


async def test_bybit_startup_sends_subscription_and_receives_message(monkeypatch) -> None:
    socket = FakeWebSocket([bybit_trade()])
    observed: dict[str, object] = {}

    def connect(*_args, **kwargs):
        observed.update(kwargs)
        return socket

    monkeypatch.setattr(bybit_module, "connect", connect)
    provider = BybitMarketDataProvider()
    stream = provider.stream((Symbol.BTC_USDT,))
    event = await anext(stream)
    assert event.trade_id == "abc-42"
    assert socket.sent[0]["op"] == "subscribe"
    assert provider.websocket_diagnostics.subscription_sent is True
    assert observed == {"ping_interval": None}
    await stream.aclose()


async def test_bybit_initial_failure_schedules_reconnect(monkeypatch) -> None:
    monkeypatch.setattr(bybit_module, "connect", lambda *_args, **_kwargs: FailedHandshake())
    monkeypatch.setattr(bybit_module.random, "uniform", lambda *_args: 0)
    provider = BybitMarketDataProvider(reconnect_initial_seconds=60)
    stream = provider.stream((Symbol.BTC_USDT,))
    task = asyncio.create_task(anext(stream))
    while provider.reconnect_count == 0:
        await asyncio.sleep(0)
    assert provider.websocket_diagnostics.handshake_failures == 1
    assert provider.websocket_diagnostics.reconnect_attempts == 1
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (RuntimeState.RECOVERY_REQUIRED, False),
        (RuntimeState.RECOVERY_BLOCKED_RESOURCE, False),
        (RuntimeState.STARTING, True),
        (RuntimeState.RECONCILING, True),
        (RuntimeState.BACKFILLING, True),
        (RuntimeState.CATCHING_UP, True),
        (RuntimeState.DEGRADED, True),
        (RuntimeState.LIVE, True),
    ],
)
def test_financial_task_gate_is_unchanged(state: RuntimeState, expected: bool) -> None:
    assert _financial_background_allowed(state) is expected


def test_diagnostics_do_not_contain_credentials_or_payloads() -> None:
    keys = set(diagnostics().snapshot())
    assert not keys.intersection({"api_key", "secret", "credentials", "payload"})


def test_ws_diagnostics_are_in_memory_only() -> None:
    value = diagnostics()
    assert not hasattr(value, "repository")


def test_timestamp_fields_are_utc() -> None:
    value = diagnostics()
    value.mark_task_created()
    assert value.task_created_at is not None
    assert value.task_created_at.tzinfo is UTC


def test_task_failure_is_surfaced() -> None:
    value = diagnostics()
    value.mark_task_started()
    value.mark_task_finished(RuntimeError("worker stopped"))
    assert value.snapshot()["last_error"]["stage"] == "background_task"
    assert value.liveness_state() is WebSocketLivenessState.TASK_NOT_RUNNING


def test_duplicate_task_creation_is_observable() -> None:
    value = diagnostics()
    value.mark_task_created()
    value.mark_task_created()
    assert value.snapshot()["task_create_count"] == 2


def test_stopped_task_has_explicit_liveness_state() -> None:
    value = diagnostics()
    value.mark_task_started()
    value.mark_task_finished()
    assert value.liveness_state() is WebSocketLivenessState.STOPPED


def test_connecting_state_is_distinct_from_failed() -> None:
    value = diagnostics()
    value.mark_task_started()
    value.mark_connect_attempt()
    assert value.liveness_state() is WebSocketLivenessState.CONNECTING


def test_handshake_failure_is_connecting_failed() -> None:
    value = diagnostics()
    value.mark_task_started()
    value.mark_connect_attempt()
    value.mark_failure(TimeoutError("open timeout"), stage="handshake", connected=False)
    assert value.liveness_state() is WebSocketLivenessState.CONNECTING_FAILED


async def test_multi_exchange_retains_all_child_task_references() -> None:
    bybit = BybitMarketDataProvider()
    coordinator = MultiExchangeLiveCoordinator(
        object(), object(), bybit, object(), (Symbol.BTC_USDT,),
        orderbook_depth=1,
        binance_orderbook_interval_seconds=60,
        snapshot_interval_seconds=60,
    )

    async def wait_for_stop() -> None:
        await coordinator._stop.wait()

    coordinator._pump_binance = wait_for_stop
    coordinator._pump_bybit = wait_for_stop
    coordinator._poll_binance_books = wait_for_stop
    coordinator._take_snapshots = wait_for_stop
    task = asyncio.create_task(coordinator.run())
    while len(coordinator.tasks) < 4:
        await asyncio.sleep(0)
    assert set(coordinator.tasks) == {
        "multi-exchange-binance",
        "multi-exchange-bybit",
        "multi-exchange-depth",
        "multi-exchange-snapshots",
    }
    assert bybit.websocket_diagnostics.task_created_at is not None
    coordinator.stop()
    await task
    assert all(item.done() for item in coordinator.tasks.values())


async def test_multi_exchange_child_exception_is_surfaced() -> None:
    bybit = BybitMarketDataProvider()
    coordinator = MultiExchangeLiveCoordinator(
        object(), object(), bybit, object(), (Symbol.BTC_USDT,),
        orderbook_depth=1,
        binance_orderbook_interval_seconds=60,
        snapshot_interval_seconds=60,
    )

    async def fail() -> None:
        raise RuntimeError("diagnostic worker failure")

    async def wait_for_stop() -> None:
        await coordinator._stop.wait()

    coordinator._pump_binance = fail
    coordinator._pump_bybit = wait_for_stop
    coordinator._poll_binance_books = wait_for_stop
    coordinator._take_snapshots = wait_for_stop
    task = asyncio.create_task(coordinator.run())
    while coordinator.errors == 0:
        await asyncio.sleep(0)
    assert coordinator.task_status()["multi-exchange-binance"]["done"] is True
    coordinator.stop()
    with pytest.raises(RuntimeError, match="diagnostic worker failure"):
        await task
