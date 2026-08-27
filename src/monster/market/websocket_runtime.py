from __future__ import annotations

from datetime import UTC, datetime, timedelta
from enum import StrEnum


class WebSocketLivenessState(StrEnum):
    STARTING = "STARTING"
    START_NOT_ATTEMPTED = "START_NOT_ATTEMPTED"
    TASK_NOT_RUNNING = "TASK_NOT_RUNNING"
    CONNECTING = "CONNECTING"
    CONNECTING_FAILED = "CONNECTING_FAILED"
    RECONNECTING = "RECONNECTING"
    CONNECTED = "CONNECTED"
    STOPPED = "STOPPED"


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _sanitize_error(exc: BaseException) -> str:
    message = " ".join(str(exc).split()) or exc.__class__.__name__
    return message[:500]


class WebSocketRuntimeDiagnostics:
    """Mutable, process-local diagnostics for one public WebSocket task.

    This records transport lifecycle only. It never contains credentials, payloads,
    financial state, or decision data.
    """

    def __init__(
        self,
        *,
        provider: str,
        endpoint: str,
        endpoint_category: str,
        startup_grace_seconds: float = 5.0,
    ) -> None:
        self.provider = provider
        self.endpoint = endpoint
        self.endpoint_category = endpoint_category
        self.startup_grace_seconds = startup_grace_seconds
        self.expected_enabled = True
        self.expected_since = _utc_now()
        self.task_created_at: datetime | None = None
        self.task_started_at: datetime | None = None
        self.task_finished_at: datetime | None = None
        self.task_create_count = 0
        self.task_running = False
        self.connected = False
        self.stage = "not_started"
        self.connect_attempts = 0
        self.successful_connections = 0
        self.disconnects = 0
        self.reconnect_attempts = 0
        self.handshake_failures = 0
        self.subscription_sent = False
        self.subscription_sent_at: datetime | None = None
        self.first_message_at: datetime | None = None
        self.last_connect_attempt_at: datetime | None = None
        self.last_connected_at: datetime | None = None
        self.last_disconnected_at: datetime | None = None
        self.reconnect_scheduled_at: datetime | None = None
        self.next_reconnect_at: datetime | None = None
        self.last_error_type: str | None = None
        self.last_error_message: str | None = None
        self.last_error_at: datetime | None = None
        self.last_error_stage: str | None = None
        self.last_error_attempt: int | None = None

    def mark_task_created(self) -> None:
        self.task_create_count += 1
        self.task_created_at = _utc_now()
        self.task_finished_at = None
        self.stage = "task_created"

    def mark_task_started(self) -> None:
        if self.task_created_at is None:
            self.mark_task_created()
        self.task_started_at = _utc_now()
        self.task_finished_at = None
        self.task_running = True
        self.stage = "task_started"

    def mark_connect_attempt(self) -> None:
        self.connect_attempts += 1
        self.last_connect_attempt_at = _utc_now()
        self.next_reconnect_at = None
        self.subscription_sent = False
        self.stage = "handshake_started"

    def mark_connected(self) -> None:
        self.successful_connections += 1
        self.connected = True
        self.last_connected_at = _utc_now()
        self.stage = "connected"

    def mark_subscription_sent(self) -> None:
        self.subscription_sent = True
        self.subscription_sent_at = _utc_now()
        self.stage = "subscription_sent"

    def mark_first_message(self) -> None:
        if self.first_message_at is None:
            self.first_message_at = _utc_now()
        self.stage = "first_message"

    def mark_failure(self, exc: BaseException, *, stage: str, connected: bool) -> None:
        now = _utc_now()
        if connected:
            self.disconnects += 1
            self.last_disconnected_at = now
        else:
            self.handshake_failures += 1
        self.connected = False
        self.last_error_type = exc.__class__.__name__
        self.last_error_message = _sanitize_error(exc)
        self.last_error_at = now
        self.last_error_stage = stage
        self.last_error_attempt = self.connect_attempts
        self.stage = "disconnected" if connected else "handshake_failed"

    def mark_reconnect_scheduled(self, delay_seconds: float) -> None:
        now = _utc_now()
        self.reconnect_attempts += 1
        self.reconnect_scheduled_at = now
        self.next_reconnect_at = now + timedelta(seconds=delay_seconds)
        self.stage = "reconnect_scheduled"

    def mark_task_finished(self, exc: BaseException | None = None) -> None:
        self.task_running = False
        self.connected = False
        self.task_finished_at = _utc_now()
        if exc is not None:
            self.last_error_type = exc.__class__.__name__
            self.last_error_message = _sanitize_error(exc)
            self.last_error_at = self.task_finished_at
            self.last_error_stage = "background_task"
            self.last_error_attempt = self.connect_attempts
            self.stage = "task_failed"
        else:
            self.stage = "stopped"

    def liveness_state(self, *, as_of: datetime | None = None) -> WebSocketLivenessState:
        now = as_of or _utc_now()
        if self.connected:
            return WebSocketLivenessState.CONNECTED
        if self.stage == "stopped":
            return WebSocketLivenessState.STOPPED
        age = (now - self.expected_since).total_seconds()
        if self.task_created_at is None:
            return (
                WebSocketLivenessState.START_NOT_ATTEMPTED
                if age >= self.startup_grace_seconds
                else WebSocketLivenessState.STARTING
            )
        if not self.task_running:
            if self.task_started_at is None and age < self.startup_grace_seconds:
                return WebSocketLivenessState.STARTING
            return WebSocketLivenessState.TASK_NOT_RUNNING
        if self.connect_attempts == 0:
            return (
                WebSocketLivenessState.START_NOT_ATTEMPTED
                if age >= self.startup_grace_seconds
                else WebSocketLivenessState.STARTING
            )
        if self.handshake_failures and self.successful_connections == 0:
            return WebSocketLivenessState.CONNECTING_FAILED
        if self.successful_connections and not self.connected:
            return WebSocketLivenessState.RECONNECTING
        return WebSocketLivenessState.CONNECTING

    def snapshot(self, *, as_of: datetime | None = None) -> dict[str, object]:
        return {
            "provider": self.provider,
            "expected_enabled": self.expected_enabled,
            "liveness_state": self.liveness_state(as_of=as_of).value,
            "endpoint": self.endpoint,
            "endpoint_category": self.endpoint_category,
            "ssl": self.endpoint.startswith("wss://"),
            "proxy_policy": "websockets_environment_default",
            "task_created": self.task_created_at is not None,
            "task_started": self.task_started_at is not None,
            "task_running": self.task_running,
            "task_create_count": self.task_create_count,
            "task_created_at": self.task_created_at,
            "task_started_at": self.task_started_at,
            "task_finished_at": self.task_finished_at,
            "stage": self.stage,
            "connected": self.connected,
            "connect_attempts": self.connect_attempts,
            "successful_connections": self.successful_connections,
            "disconnects": self.disconnects,
            "reconnect_attempts": self.reconnect_attempts,
            "handshake_failures": self.handshake_failures,
            "subscription_sent": self.subscription_sent,
            "subscription_sent_at": self.subscription_sent_at,
            "first_message_at": self.first_message_at,
            "last_connect_attempt_at": self.last_connect_attempt_at,
            "last_connected_at": self.last_connected_at,
            "last_disconnected_at": self.last_disconnected_at,
            "reconnect_scheduled_at": self.reconnect_scheduled_at,
            "next_reconnect_at": self.next_reconnect_at,
            "last_error": {
                "exception_type": self.last_error_type,
                "message": self.last_error_message,
                "timestamp": self.last_error_at,
                "stage": self.last_error_stage,
                "endpoint_category": self.endpoint_category,
                "attempt": self.last_error_attempt,
            },
        }
