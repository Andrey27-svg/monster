"""Small read-only operator projections over existing Monster state."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from typing import Any

from monster.forward.models import EnrollmentStatus, ExperimentState
from monster.forward.repository import ForwardRepository


MILESTONES = (10, 30, 50, 100)


def next_milestone(completed: int) -> int | None:
    return next((value for value in MILESTONES if completed < value), None)


async def forward_operator_snapshot(
    repository: ForwardRepository,
    *,
    experiment_id: str | None = None,
) -> dict[str, Any]:
    """Build a bounded read-only Phase 8.6 projection from indexed records."""
    experiments = await repository.list_experiments()
    if experiment_id is not None:
        experiment = next(
            (item for item in experiments if item.experiment_id == experiment_id),
            None,
        )
    else:
        active = [
            item for item in experiments
            if item.state in {
                ExperimentState.SEALED,
                ExperimentState.COLLECTING,
                ExperimentState.PAUSED,
            }
        ]
        values = active or experiments
        experiment = max(
            values,
            key=lambda item: (item.created_at, item.experiment_id),
            default=None,
        )
    if experiment is None:
        raise LookupError("No forward experiment found")

    enrollments = await repository.list_enrollments(experiment.experiment_id)
    results = await repository.list_results(experiment.experiment_id)
    links = await repository.list_autopsy_links(experiment.experiment_id)
    milestones = await repository.list_milestones(experiment.experiment_id)
    latest_links: dict[str, Any] = {}
    for link in links:
        current = latest_links.get(link.enrollment_id)
        if current is None or (link.attempt, link.created_at, link.link_id) > (
            current.attempt,
            current.created_at,
            current.link_id,
        ):
            latest_links[link.enrollment_id] = link
    result_ids = {item.enrollment_id for item in results}
    eligible = [item for item in enrollments if item.eligible]
    states = Counter(item.state for item in latest_links.values())
    completed = len(results)
    return {
        "experiment_id": experiment.experiment_id,
        "name": experiment.name,
        "state": experiment.state.value,
        "sealed_at": experiment.sealed_at,
        "baseline_fingerprint": experiment.frozen.baseline_fingerprint,
        "financial_config_fingerprint": experiment.config_fingerprint,
        "experiment_fingerprint": experiment.fingerprint,
        "candidates": len(enrollments),
        "eligible": len(eligible),
        "enrolled": len(eligible),
        "open_trades": sum(
            item.enrollment_id not in result_ids for item in eligible
        ),
        "completed_trades": completed,
        "autopsied": states[EnrollmentStatus.AUTOPSY_COMPLETE],
        "pending_autopsy": sum(
            item.enrollment_id in result_ids
            and (
                item.enrollment_id not in latest_links
                or latest_links[item.enrollment_id].state
                in {
                    EnrollmentStatus.READY_FOR_AUTOPSY,
                    EnrollmentStatus.AUTOPSY_PENDING,
                }
            )
            for item in eligible
        ),
        "failed_autopsy": states[EnrollmentStatus.AUTOPSY_FAILED],
        "sample_warning": (
            "No completed forward trades yet."
            if completed == 0
            else "Sample is preliminary; do not evaluate performance before N=100."
        ),
        "milestones_reached": [item.completed_trades for item in milestones],
        "milestone_targets": list(MILESTONES),
        "next_milestone": next_milestone(completed),
    }


def parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, str):
        try:
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if result.tzinfo is None or result.utcoffset() is None:
        return None
    return result.astimezone(UTC)


def age_seconds(value: Any, now: datetime) -> float | None:
    timestamp = parse_time(value)
    if timestamp is None:
        return None
    return max(0.0, (now.astimezone(UTC) - timestamp).total_seconds())


def market_projection(
    market: dict[str, Any],
    venues: dict[str, Any],
    *,
    now: datetime,
) -> dict[str, Any]:
    symbols = market.get("symbols") or {}
    values = list(symbols.values())
    update_times = [
        parse_time((item.get("last_market_update") or {}).get("received_at"))
        for item in values
    ]
    update_times = [item for item in update_times if item is not None]
    venue_values = venues.get("venues") or {}
    return {
        "monitored_symbols": len(symbols),
        "fresh_candles": sum(bool(item.get("candle_fresh")) for item in values),
        "stale_candles": [
            symbol for symbol, item in symbols.items()
            if not item.get("candle_fresh")
        ],
        "stale_trades": [
            symbol for symbol, item in symbols.items()
            if not item.get("trade_stream_fresh")
        ],
        "binance_health": _venue_health(
            venue_values.get("BINANCE"),
            connected=market.get("connection_status") == "connected",
        ),
        "bybit_health": _venue_health(venue_values.get("BYBIT")),
        "gaps": {
            symbol: item.get("gap_reason")
            for symbol, item in symbols.items()
            if item.get("gap_reason")
        },
        "latest_update_age_seconds": (
            max(0.0, (now.astimezone(UTC) - max(update_times)).total_seconds())
            if update_times else None
        ),
    }


def _venue_health(value: dict[str, Any] | None, *, connected: bool | None = None) -> str:
    if value is None:
        if connected is True:
            return "OK"
        return "FAIL"
    state = str(value.get("state", "UNAVAILABLE")).upper()
    if state == "HEALTHY":
        return "OK"
    if state in {"DEGRADED", "STALE", "RECOVERING"}:
        return "WARN"
    return "FAIL"


def warnings_projection(
    ready: dict[str, Any],
    runtime: dict[str, Any],
    market: dict[str, Any],
    venues: dict[str, Any],
    intelligence: dict[str, Any],
    *,
    now: datetime,
) -> list[dict[str, Any]]:
    warnings: list[dict[str, Any]] = []

    def add(component: str, severity: str, reason: str, blocking: bool, last_seen=None):
        key = (component, severity, reason, blocking)
        if any((item["component"], item["severity"], item["reason"], item["blocks_financial_readiness"]) == key for item in warnings):
            return
        warnings.append({
            "component": component,
            "severity": severity,
            "reason": reason,
            "since": None,
            "last_seen": last_seen or now.astimezone(UTC).isoformat(),
            "blocks_financial_readiness": blocking,
        })

    if not ready.get("database_available", False):
        add("Database", "ERROR", "database_unavailable", True)
    for reason in ready.get("reasons") or ():
        add("Financial readiness", "ERROR", str(reason), True)
    for reason in ready.get("warnings") or ():
        if str(reason).startswith("stale_trade_data:"):
            # Per-symbol rows below are clearer than repeating one aggregate.
            continue
        add("Market", "WARNING", str(reason), False)
    for reason in runtime.get("warnings") or ():
        add(
            "Runtime",
            "ERROR" if not runtime.get("live_ready") else "WARNING",
            str(reason),
            not runtime.get("live_ready", False),
            runtime.get("last_heartbeat"),
        )
    for symbol, item in (market.get("symbols") or {}).items():
        if not item.get("candle_fresh"):
            add(
                "Market candle", "ERROR", f"stale_candle:{symbol}", True,
                (item.get("last_closed_candle") or {}).get("close_time"),
            )
        if not item.get("trade_stream_fresh"):
            add(
                "Trade stream", "WARNING", f"stale_trade:{symbol}", False,
                (item.get("last_market_update") or {}).get("received_at"),
            )
        if item.get("gap_reason"):
            add("Market gap", "ERROR", f"{symbol}:{item['gap_reason']}", True)
    for name, item in (venues.get("venues") or {}).items():
        if str(item.get("state", "")).upper() != "HEALTHY":
            blocking = name == "BINANCE" and not bool(item.get("connected"))
            add(
                name.title(),
                "ERROR" if blocking else "WARNING",
                ",".join(item.get("reasons") or ()) or str(item.get("state")),
                blocking,
                max(
                    filter(None, (
                        item.get("last_trade_time"),
                        item.get("last_closed_candle_time"),
                        item.get("last_orderbook_time"),
                    )),
                    default=None,
                ),
            )
    for reason in intelligence.get("warnings") or ():
        add("External Intelligence", "WARNING", str(reason), False)
    return sorted(
        warnings,
        key=lambda item: (
            not item["blocks_financial_readiness"],
            item["component"],
            item["reason"],
        ),
    )
