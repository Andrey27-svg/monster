"""Human-readable, read-only Monster operator CLI."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from typing import Any, Awaitable, Callable, Sequence

import httpx

from monster.operator import age_seconds, market_projection, warnings_projection


DEFAULT_URL = "http://127.0.0.1:8000"


class OperatorAPIError(RuntimeError):
    pass


class OperatorClient:
    """GET-only localhost client. Mutation methods are intentionally absent."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout_seconds: float = 5.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            timeout=self.timeout_seconds,
            follow_redirects=False,
            trust_env=False,
            transport=self.transport,
        )

    async def _get_with_client(
        self,
        client: httpx.AsyncClient,
        path: str,
        *,
        optional: bool = False,
    ) -> Any:
        try:
            response = await client.get(path)
        except httpx.HTTPError as exc:
            raise OperatorAPIError(
                f"GET {self.base_url}{path} failed: {type(exc).__name__}: {exc}"
            ) from exc
        if optional and response.status_code in {404, 503}:
            return None
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            body = response.text.strip().replace("\n", " ")[:500]
            raise OperatorAPIError(
                f"GET {self.base_url}{path} returned HTTP {response.status_code}"
                f"{f': {body}' if body else ''}"
            ) from exc
        try:
            return response.json()
        except ValueError as exc:
            content_type = response.headers.get("content-type", "unknown")
            raise OperatorAPIError(
                f"GET {self.base_url}{path} returned invalid JSON "
                f"(HTTP {response.status_code}, content-type={content_type})"
            ) from exc

    async def get(self, path: str, *, optional: bool = False) -> Any:
        async with self._client() as client:
            return await self._get_with_client(client, path, optional=optional)

    async def get_many(self, paths: Sequence[str]) -> dict[str, Any]:
        async with self._client() as client:
            values = await asyncio.gather(*(
                self._get_with_client(client, path) for path in paths
            ))
        return dict(zip(paths, values, strict=True))


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description=__doc__)
    value.add_argument(
        "command",
        choices=(
            "status", "n", "experiment", "sources", "market", "warnings",
            "funnel", "watchdog", "coverage",
            "universe", "universe-audit",
            "research-strategies",
            "derivatives", "derivatives-coverage",
            "timeframes", "market-context", "breadth", "stablecoins",
            "context-coverage",
            "research-evidence", "research-coverage", "research-overlap",
            "research-diagnostics",
            "onchain", "whales", "events", "influence", "tokenomics", "whitepaper",
            "integrity", "pump", "pump-history", "missed", "decision-quality",
            "forward-quality", "coverage-explain", "daily-report",
        ),
    )
    value.add_argument("symbol", nargs="?", help="optional canonical symbol, e.g. BTC/USDT")
    value.add_argument("--url", default=DEFAULT_URL, help="local Monster API base URL")
    value.add_argument("--json", action="store_true", dest="as_json")
    value.add_argument("--as-of", default=None, help="UTC ISO timestamp for universe query")
    value.add_argument("--current-as-of", default=None, help="UTC ISO comparison timestamp")
    value.add_argument("--venue", action="append", choices=("BINANCE", "BYBIT"), default=None)
    value.add_argument("--market-type", choices=("SPOT", "PERPETUAL", "FUTURE", "OPTION"), default="SPOT")
    value.add_argument("--quote", default=None, help="optional quote asset filter")
    value.add_argument("--knowledge-mode", choices=("KNOWN_AT_TIME", "VALIDATED_HISTORICAL"), default=None)
    value.add_argument(
        "--window",
        choices=(
            "current_session", "last_1h", "last_6h", "last_24h",
            "current", "24h", "7d", "all",
        ),
        default=None,
        help="diagnostic aggregation window for funnel/watchdog",
    )
    return value


def _fmt_bool(value: Any) -> str:
    return "TRUE" if bool(value) else "FALSE"


def _fmt_time(value: Any) -> str:
    if not value:
        return "—"
    return str(value).replace("T", " ").replace("Z", " UTC")


def _fmt_age(value: float | None) -> str:
    if value is None:
        return "unknown"
    if value < 60:
        return f"{value:.1f}s"
    if value < 3600:
        return f"{value / 60:.1f}m"
    return f"{value / 3600:.1f}h"


def _fmt_number(value: Any, digits: int = 4) -> str:
    if value is None:
        return "n/a"
    return f"{float(value):.{digits}f}"


def _fmt_duration(value: float) -> str:
    seconds = max(0, int(value))
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours or days:
        parts.append(f"{hours}h")
    if minutes or hours or days:
        parts.append(f"{minutes}m")
    parts.append(f"{seconds}s")
    return " ".join(parts)


def _short(value: Any) -> str:
    text = str(value or "")
    return text if len(text) <= 16 else f"{text[:12]}…{text[-4:]}"


def _table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    text_rows = [[str(value) for value in row] for row in rows]
    widths = [len(header) for header in headers]
    for row in text_rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))
    line = "  ".join(header.ljust(widths[index]) for index, header in enumerate(headers))
    separator = "  ".join("-" * width for width in widths)
    body = [
        "  ".join(cell.ljust(widths[index]) for index, cell in enumerate(row))
        for row in text_rows
    ]
    return "\n".join((line, separator, *body))


async def status_snapshot(client: OperatorClient, now: datetime) -> dict[str, Any]:
    ready = await client.get("/ready")
    optional_paths = (
        "/runtime/status", "/market/status", "/market/multi-exchange/status",
        "/intelligence/status", "/agents/status",
    )
    optional = await asyncio.gather(
        *(client.get(path, optional=True) for path in optional_paths)
    )
    data = dict(zip(optional_paths, optional, strict=True))
    runtime = data["/runtime/status"] or {}
    market = data["/market/status"] or {"symbols": {}}
    venues = data["/market/multi-exchange/status"] or {"venues": {}}
    intelligence = data["/intelligence/status"] or {
        "state": "UNAVAILABLE", "enabled_sources": 0, "warnings": []
    }
    agent = data["/agents/status"] or {"state": "ERROR"}
    market_view = market_projection(market, venues, now=now)
    current_warnings = warnings_projection(
        ready, runtime, market, venues, intelligence, now=now
    )
    started = age_seconds(runtime.get("started_at"), now)
    return {
        "monster": runtime.get("runtime_state", "UNKNOWN"),
        "database": "OK" if ready.get("database_available") else "FAIL",
        "binance": market_view["binance_health"],
        "bybit": market_view["bybit_health"],
        "external_intelligence": intelligence.get("state", "UNAVAILABLE"),
        "enabled_sources": intelligence.get("enabled_sources", 0),
        "agent_sandbox": agent.get("state", "ERROR"),
        "financial_readiness": bool(ready.get("ready")),
        "new_risk_allowed": bool(runtime.get("new_risk_allowed")),
        "uptime_seconds": started,
        "last_market_update_age_seconds": market_view["latest_update_age_seconds"],
        "warnings_count": len(current_warnings),
        "warnings": current_warnings,
    }


def render_status(data: dict[str, Any]) -> str:
    return "\n".join((
        f"Monster: {data['monster']}",
        f"Database: {data['database']}",
        f"Binance: {data['binance']}",
        f"Bybit: {data['bybit']}",
        f"External Intelligence: {data['external_intelligence']}",
        f"Enabled sources: {data['enabled_sources']}",
        f"Agent Sandbox: {data['agent_sandbox']}",
        f"Financial readiness: {_fmt_bool(data['financial_readiness'])}",
        f"New risk allowed: {_fmt_bool(data['new_risk_allowed'])}",
        f"Uptime: {_fmt_duration(data['uptime_seconds'] or 0)}",
        f"Last market update age: {_fmt_age(data['last_market_update_age_seconds'])}",
        f"Warnings count: {data['warnings_count']}",
    ))


def render_n(data: dict[str, Any]) -> str:
    lines = [
        f"Experiment: {data['name']}",
        f"State: {data['state']}",
        f"N completed: {data['completed_trades']} (authoritative ledger)",
        f"Open trades: {data['open_trades']}",
        f"Eligible: {data['eligible']}",
        f"Enrolled: {data['enrolled']}",
        f"Autopsied: {data['autopsied']}",
        f"Next milestone: {data['next_milestone'] or 'complete'}",
    ]
    if "live_coverage_percentage" in data:
        lines.extend((
            f"Live coverage: {_fmt_percentage(data['live_coverage_percentage'])}",
            f"Decision coverage: {_fmt_percentage(data['decision_coverage_percentage'])}",
        ))
    if data.get("integrity_status"):
        lines.extend((
            f"Integrity: {data['integrity_status']}",
            f"Legacy result rows: {data.get('legacy_result_rows', 'n/a')}",
            f"Ledger sequence: {data.get('ledger_last_sequence', 'n/a')}",
        ))
    if data["completed_trades"] == 0:
        lines.extend(("", "No completed forward trades yet."))
    return "\n".join(lines)


def render_experiment(data: dict[str, Any]) -> str:
    milestones = ", ".join(map(str, data["milestones_reached"])) or "none"
    targets = " / ".join(map(str, data["milestone_targets"]))
    return "\n".join((
        f"Experiment: {data['name']}",
        f"Experiment ID: {data['experiment_id']}",
        f"State: {data['state']}",
        f"Sealed at: {_fmt_time(data['sealed_at'])}",
        f"Baseline fingerprint: {_short(data['baseline_fingerprint'])}",
        f"Financial config fingerprint: {_short(data['financial_config_fingerprint'])}",
        f"Completed trades: {data['completed_trades']}",
        f"Open trades: {data['open_trades']}",
        f"Candidates: {data['candidates']}",
        f"Eligible: {data['eligible']}",
        f"Enrolled: {data['enrolled']}",
        f"Autopsied: {data['autopsied']}",
        f"Pending autopsy: {data['pending_autopsy']}",
        f"Failed autopsy: {data['failed_autopsy']}",
        f"Sample warning: {data['sample_warning']}",
        f"Milestones reached: {milestones}",
        f"Milestone targets: {targets}",
        f"Next milestone: {data['next_milestone'] or 'complete'}",
    ))


def sources_projection(values: list[dict[str, Any]]) -> dict[str, Any]:
    rows = []
    counters = {"healthy": 0, "degraded": 0, "failed": 0}
    for source in values:
        health = source.get("health") or {}
        cursor = source.get("cursor") or {}
        state = str(health.get("state") or cursor.get("health") or "RECOVERING")
        if state == "HEALTHY":
            counters["healthy"] += 1
        elif state in {"DEGRADED", "STALE", "RATE_LIMITED", "RECOVERING"}:
            counters["degraded"] += 1
        else:
            counters["failed"] += 1
        rows.append({
            "name": source.get("name") or source.get("source_id"),
            "enabled": bool(source.get("enabled")),
            "health": state,
            "last_successful_fetch": health.get("last_successful_poll") or cursor.get("last_successful_poll"),
            "last_error": health.get("detail") or "—",
            "documents_collected": int(source.get("documents_collected", 0)),
            "cursor_backfill": f"{cursor.get('backfill_status', 'NOT_STARTED')} / {cursor.get('last_seen_document') or 'no cursor'}",
        })
    return {
        "sources": rows,
        "enabled_sources": sum(item["enabled"] for item in rows),
        **counters,
    }


def render_sources(data: dict[str, Any]) -> str:
    rows = [
        (
            item["name"], "YES" if item["enabled"] else "NO", item["health"],
            _fmt_time(item["last_successful_fetch"]), item["last_error"],
            item["documents_collected"], item["cursor_backfill"],
        )
        for item in data["sources"]
    ]
    table = _table(
        ("Source", "Enabled", "Health", "Last success", "Last error", "Docs", "Cursor / backfill"),
        rows,
    )
    totals = (
        f"Enabled sources: {data['enabled_sources']}  Healthy: {data['healthy']}  "
        f"Degraded: {data['degraded']}  Failed: {data['failed']}"
    )
    return f"{table}\n\n{totals}"


def render_market(data: dict[str, Any]) -> str:
    return "\n".join((
        f"Monitored symbols: {data['monitored_symbols']}",
        f"Fresh candles: {data['fresh_candles']}",
        f"Stale candles: {', '.join(data['stale_candles']) or 'none'}",
        f"Stale trades: {', '.join(data['stale_trades']) or 'none'}",
        f"Binance: {data['binance_health']}",
        f"Bybit: {data['bybit_health']}",
        f"Gaps: {len(data['gaps'])}",
        f"Latest update age: {_fmt_age(data['latest_update_age_seconds'])}",
    ))


def render_warnings(values: list[dict[str, Any]]) -> str:
    if not values:
        return "No current warnings or errors."
    return _table(
        ("Component", "Severity", "Reason", "Since / last seen", "Blocks readiness"),
        [
            (
                item["component"], item["severity"], item["reason"],
                _fmt_time(item["since"] or item["last_seen"]),
                "YES" if item["blocks_financial_readiness"] else "NO",
            )
            for item in values
        ],
    )


def _metric(value: dict[str, Any]) -> str:
    return (
        str(value.get("value"))
        if value.get("availability") == "AVAILABLE"
        else "NOT_AVAILABLE"
    )


def render_funnel(data: dict[str, Any]) -> str:
    window = data["windows"][data["selected_window"]]
    labels = (
        ("Market evaluations", "market_evaluations"),
        ("Scanner evaluations", "scanner_evaluations"),
        ("Scanner interesting/high attention", "scanner_interesting"),
        ("Decision evaluations", "decision_evaluations"),
        ("Near misses", "near_misses"),
        ("OPEN_LONG candidates", "open_long_candidates"),
        ("Risk evaluated", "risk_evaluated"),
        ("Risk approved/reduced/rejected", None),
        ("Paper order attempts", "paper_order_attempts"),
        ("Paper opened", "paper_opened"),
        ("Forward eligible", "forward_eligible"),
        ("Forward enrolled", "forward_enrolled"),
        ("Completed", "completed"),
    )
    lines = [f"Decision Funnel — {data['selected_window']}", ""]
    for label, key in labels:
        if key is None:
            value = "/".join(
                _metric(window[item])
                for item in ("risk_approved", "risk_reduced", "risk_rejected")
            )
        else:
            value = _metric(window[key])
        lines.append(f"{label}: {value}")
    lines.extend(("", "Top rejection reasons:"))
    reasons = window.get("top_rejection_reasons") or ()
    if not reasons:
        lines.append(
            "none"
            if window["decision_evaluations"].get("availability") == "AVAILABLE"
            else "NOT_AVAILABLE"
        )
    else:
        lines.extend(
            f"{item['reason_code']}: {item['count']} ({item['percentage_of_evaluations']:.1f}%)"
            for item in reasons[:10]
        )
    lines.extend((
        "",
        f"Last decision evaluation: {_fmt_time(data.get('last_decision_evaluation_at'))}",
        f"Last candidate: {_fmt_time(data.get('last_candidate_at'))}",
    ))
    if data.get("warnings"):
        lines.append("Diagnostics warnings: " + ", ".join(data["warnings"]))
    return "\n".join(lines)


def render_watchdog(data: dict[str, Any]) -> str:
    return "\n".join((
        "Monster Watchdog",
        "",
        f"Runtime: {data['runtime']}",
        f"Database: {data['database']}",
        f"Market: {data['market']}",
        f"Candles: {data['candles']}",
        f"Features: {data['features']}",
        f"Scanner: {data['scanner']}",
        f"Decision Engine: {data['decision_engine']}",
        f"Risk Engine: {data['risk_engine']}",
        f"Forward enrollment: {data['forward_enrollment']}",
        f"Phase 8.6: {data.get('experiment_state') or 'UNKNOWN'}",
        f"N: {data.get('completed_trades') if data.get('completed_trades') is not None else 'NOT_AVAILABLE'}",
        "",
        f"Last decision evaluation: {_fmt_time(data.get('last_decision_evaluation_at'))}",
        f"Last candidate: {_fmt_time(data.get('last_candidate_at'))}",
        "",
        f"Verdict: {data['verdict']}",
        f"Diagnosis: {data['diagnosis_code']}",
        f"Explanation: {data['explanation']}",
    ))


def _coverage_metric(value: dict[str, Any]) -> Any:
    return value.get("value") if value.get("availability") == "AVAILABLE" else None


def _fmt_percentage(value: Any) -> str:
    if value is None:
        return "NOT_AVAILABLE"
    return f"{float(value):.2f}%"


def render_coverage(data: dict[str, Any]) -> str:
    decision = data["decision"]
    live = _coverage_metric(data["live_seconds"])
    financial = _coverage_metric(data["financial_ready_seconds"])
    offline = _coverage_metric(data["offline_seconds"])
    duration = lambda name: (
        _fmt_duration(_coverage_metric(data[name]))
        if name in data and _coverage_metric(data[name]) is not None
        else "NOT_AVAILABLE"
    )
    provenance = ", ".join(
        f"{item['mode']}={item['events']}" for item in data["provenance"]
    )
    hour_rows = [
        (item["label"], _fmt_percentage(item["coverage_percentage"]))
        for item in data["utc_hours"] if item["calendar_seconds"]
    ]
    lines = [
        "Phase 8.6 Coverage",
        "",
        f"Window: {data['window']}",
        f"Calendar age/window: {_fmt_duration(data['calendar_seconds'])}",
        f"Monster LIVE: {_fmt_duration(live) if live is not None else 'NOT_AVAILABLE'}",
        f"Financial-ready (proven): {_fmt_duration(financial) if financial is not None else 'NOT_AVAILABLE'}",
        f"Offline: {_fmt_duration(offline) if offline is not None else 'NOT_AVAILABLE'}",
        f"DEGRADED: {duration('degraded_seconds')}",
        f"RECOVERING: {duration('recovering_seconds')}",
        f"BACKFILLING: {duration('backfilling_seconds')}",
        f"CATCHING_UP: {duration('catching_up_seconds')}",
        f"LIVE coverage: {_fmt_percentage(_coverage_metric(data['live_coverage_percentage']))}",
        f"Financial-ready coverage: {_fmt_percentage(_coverage_metric(data['financial_ready_coverage_percentage']))}",
        f"Decision coverage while LIVE: {_fmt_percentage(decision['coverage_percentage'])}",
        f"Decision cycles expected/complete/partial/missed: {decision['expected_cycles']}/{decision['complete_cycles']}/{decision['partial_cycles']}/{decision['missed_live_cycles']}",
        f"N completed: {data['completed_trades']}",
        f"Open trades: {data['open_trades']}",
        f"Coverage quality: {data['coverage_quality']}",
        f"Reason: {data['quality_reason']}",
        f"Provenance events: {provenance}",
    ]
    if hour_rows:
        lines.extend(("", "UTC hour coverage:", _table(("Hour", "LIVE"), hour_rows)))
    group_rows = [
        (item["label"], _fmt_percentage(item["coverage_percentage"]))
        for item in data.get("utc_groups", ()) if item["calendar_seconds"]
    ]
    if group_rows:
        lines.extend(("", "UTC group coverage:", _table(("Hours", "LIVE"), group_rows)))
    day_rows = [
        (item["label"], _fmt_percentage(item["coverage_percentage"]))
        for item in data.get("weekday_weekend", ()) if item["calendar_seconds"]
    ]
    if day_rows:
        lines.extend(("", "Weekday/weekend:", _table(("Period", "LIVE"), day_rows)))
    return "\n".join(lines)


def render_universe(data: dict[str, Any]) -> str:
    rows = [
        (item["symbol_at_time"], item["venue"], item["quote_asset"],
         item["status_at_time"], item["eligibility"], item["quality"])
        for item in data.get("items", ())
    ]
    lines = [
        f"Universe as-of: {_fmt_time(data.get('as_of'))}",
        f"Coverage: {data.get('coverage', 'UNKNOWN')}",
        f"Policy: {data.get('universe_policy_version', 'UNKNOWN')}",
        f"Known instruments: {len(rows)}",
        f"Trading: {sum(item.get('status_at_time') == 'TRADING' for item in data.get('items', ())) }",
        f"Inactive: {sum(item.get('status_at_time') in {'DELISTED', 'INACTIVE'} for item in data.get('items', ())) }",
        f"Unknown metadata: {sum(item.get('quality') != 'COMPLETE' for item in data.get('items', ())) }",
        f"Eligible: {len(data.get('eligible_instrument_ids', ())) }",
    ]
    if rows:
        lines.extend(("", _table(("Symbol", "Venue", "Quote", "Status", "Eligibility", "Quality"), rows)))
    if data.get("warnings"):
        lines.append("Warnings: " + ", ".join(data["warnings"]))
    return "\n".join(lines)


def render_universe_audit(data: dict[str, Any]) -> str:
    return "\n".join((
        f"Historical as-of: {_fmt_time(data.get('historical_as_of'))}",
        f"Current as-of: {_fmt_time(data.get('current_as_of'))}",
        f"Known then: {data.get('assets_known_at_historical_t', 0)}",
        f"Still active: {data.get('assets_still_active_today', 0)}",
        f"Later inactive/delisted: {data.get('assets_later_delisted_or_inactive', 0)}",
        f"Unknown future status: {data.get('assets_with_unknown_future_status', 0)}",
        f"Lost: {data.get('historical_universe_lost_percentage')}",
        f"Coverage: {data.get('coverage', 'UNKNOWN')}",
    ))


def render_research_strategies(data: dict[str, Any]) -> str:
    comparison = data.get("comparison", data)
    rows = []
    for report in comparison.get("reports", ()):
        metrics = report["metrics"]
        value = metrics.get("return_pct")
        return_pct = "n/a" if value is None else f"{float(value) * 100:.3f}%"
        expectancy = metrics.get("net_expectancy_after_costs_rub")
        rows.append((
            report["strategy_id"], metrics["closed_trades"], return_pct,
            "n/a" if expectancy is None else f"{float(expectancy):.4f}",
            "n/a" if metrics.get("profit_factor") is None else f"{float(metrics['profit_factor']):.3f}",
            f"{float(metrics['max_drawdown_pct']) * 100:.3f}%",
            report["verdict"],
        ))
    return "\n".join((
        "Alternative Strategy Research Pack v1 - exploratory only",
        f"Dataset: {comparison.get('manifest', {}).get('dataset_start')} -> {comparison.get('manifest', {}).get('dataset_end')}",
        "",
        _table(("Strategy", "Trades", "Return", "Net Exp", "PF", "Max DD", "Verdict"), rows),
        "",
        "No edge is proven; results must not be deployed or used to alter Phase 8.6.",
    ))


def render_derivatives(data: dict[str, Any]) -> str:
    snapshots = data.get("snapshots")
    if snapshots is None:
        snapshots = [data]
    rows = []
    for item in snapshots:
        venues = item.get("venues", {})
        binance = venues.get("BINANCE", {})
        bybit = venues.get("BYBIT", {})
        rows.append((
            item.get("symbol", "?"), item.get("market_state", "?"),
            item.get("agreement", {}).get("overall", "?"),
            binance.get("funding_state", "?"), bybit.get("funding_state", "?"),
            _fmt_number(binance.get("basis_pct")), _fmt_number(bybit.get("basis_pct")),
            item.get("coverage", "?"),
        ))
    return "\n".join((
        "Derivatives Intelligence - research/shadow only",
        _table(("Symbol", "State", "Agreement", "BN Funding", "BB Funding", "BN Basis%", "BB Basis%", "Coverage"), rows),
        "No derivatives value is a trading signal or financial-readiness dependency.",
    ))


def render_derivatives_coverage(data: dict[str, Any]) -> str:
    rows = []
    for item in data.get("coverage", ()):
        ratio = item.get("coverage_ratio")
        rows.append((
            item["venue"], item["symbol"], item["data_type"],
            item["actual_observations"],
            item.get("expected_observations") if item.get("expected_observations") is not None else "n/a",
            "n/a" if ratio is None else f"{float(ratio) * 100:.1f}%",
            item["classification"],
        ))
    return "\n".join((
        "Derivatives bounded-pilot coverage",
        _table(("Venue", "Symbol", "Type", "Actual", "Expected", "Ratio", "Class"), rows),
        data.get("denominator_warning", "Coverage is not complete exchange history."),
    ))


def render_timeframes(data: dict[str, Any]) -> str:
    rows = []
    for name, item in data.get("contexts", {}).items():
        rows.append((name, item.get("trend_state"), item.get("volatility_state"),
                     item.get("momentum_state"), _fmt_number(item.get("candle_return")),
                     item.get("valid_candles"), ",".join(item.get("quality_issues", ())) or "—"))
    return "\n".join((
        f"Multi-timeframe context - {data.get('symbol', '?')} (research/shadow only)",
        f"Alignment: {data.get('alignment_state')}  score={_fmt_number(data.get('alignment_score'))}",
        _table(("TF", "Trend", "Volatility", "Momentum", "Return", "Candles", "Quality"), rows),
    ))


def render_market_context(data: dict[str, Any]) -> str:
    breadth = data.get("breadth", {}).get("metrics", {})
    rows = [(tf, value.get("positive_symbols"), value.get("valid_symbols"),
             value.get("configured_universe"), _fmt_number(value.get("equal_weight_return")))
            for tf, value in breadth.items()]
    return "\n".join((
        "Crypto Market Context - research/shadow only",
        f"Health: {data.get('health', {}).get('state')}  Leadership: {data.get('leadership', {}).get('state')}",
        _table(("TF", "Positive", "Valid", "Universe", "EW return"), rows),
        "No context state is a trading signal or financial-readiness dependency.",
    ))


def render_breadth(data: dict[str, Any]) -> str:
    rows = []
    for tf, item in data.get("metrics", {}).items():
        ratio = item.get("positive_ratio")
        rows.append((tf, item.get("positive_symbols"), item.get("valid_symbols"),
                     item.get("configured_universe"), "n/a" if ratio is None else f"{float(ratio)*100:.1f}%",
                     item.get("above_sma20"), item.get("above_sma20_valid")))
    return "\n".join(("Market breadth - explicit valid/configured denominators",
                       _table(("TF", "+", "Valid", "Universe", "+ ratio", ">SMA20", "SMA20 valid"), rows)))


def render_stablecoins(data: dict[str, Any]) -> str:
    rows = [(name, _fmt_number(item.get("observed_price_usd"), 6),
             _fmt_number(item.get("deviation_from_one"), 6), item.get("state"),
             item.get("stale"), item.get("source_disagreement"))
            for name, item in data.get("values", {}).items()]
    return "\n".join(("Stablecoin health - research/shadow only",
                       _table(("Asset", "USD price", "Deviation", "State", "Stale", "Disagree"), rows),
                       f"USDT/USDC: {_fmt_number(data.get('usdt_usdc'), 6)}"))


def render_context_coverage(data: dict[str, Any]) -> str:
    rows = [(item["symbol"], item["timeframe"], item["complete_candles"],
             item["partial_candles"], item["missing_candles"], item["expected_candles"],
             "n/a" if item.get("ratio") is None else f"{float(item['ratio'])*100:.1f}%")
            for item in data.get("coverage", ())]
    return "\n".join(("Market-context bounded coverage",
                       _table(("Symbol", "TF", "Complete", "Partial", "Missing", "Expected", "Ratio"), rows),
                       data.get("denominator_warning", "Bounded pilot only.")))


def render_research_evidence(data: dict[str, Any]) -> str:
    value = data.get("collector", {})
    return "\n".join((
        "Continuous Research Evidence — financially isolated",
        f"Collector: {value.get('health', 'UNKNOWN')}",
        f"Running: {_fmt_bool(value.get('running'))}",
        f"Activation: {value.get('activation', 'ACTIVATED')}",
        f"Last snapshot: {_fmt_time(value.get('last_snapshot_at') or data.get('latest_snapshot_at'))}",
        f"Complete last: {_fmt_time(value.get('last_complete_snapshot_at'))}",
        f"Snapshots: {value.get('snapshots_total', data.get('stored_symbol_snapshots', 0))}",
        f"Errors: {value.get('errors_total', 0)}  Dropped: {value.get('dropped_events', 0)}",
    ))


def render_research_coverage(data: dict[str, Any]) -> str:
    return "\n".join((
        f"Research evidence coverage — {data.get('window')}",
        f"Expected symbol-minutes: {data.get('expected_symbol_minutes', 0)}",
        f"Actual / complete / partial: {data.get('actual_snapshots', 0)} / {data.get('complete_snapshots', 0)} / {data.get('partial_snapshots', 0)}",
        f"Missing: {data.get('missing_snapshots', 0)}",
        f"Joint coverage: {float(data.get('joint_evaluable_percentage', 0)):.4f}%",
        f"First / last complete: {_fmt_time(data.get('first_fully_evaluable_timestamp'))} / {_fmt_time(data.get('last_fully_evaluable_timestamp'))}",
        "Denominator: " + data.get("denominator_explanation", "unknown"),
    ))


def render_research_overlap(data: dict[str, Any]) -> str:
    missing = data.get("missing_component_breakdown", {})
    top = ", ".join(f"{key}={value}" for key, value in list(missing.items())[:5]) or "none"
    return "\n".join((
        f"Joint evaluable research overlap — {data.get('window')}",
        f"Fully evaluable / expected: {data.get('fully_evaluable_symbol_minutes', 0)} / {data.get('expected_symbol_minutes', 0)}",
        f"Percentage: {float(data.get('joint_evaluable_percentage', 0)):.4f}%",
        f"Longest continuous full-universe window: {data.get('longest_continuous_fully_evaluable_window_minutes', 0)}m",
        f"Top missing: {top}",
        "Denominator: " + data.get("denominator_explanation", "unknown"),
    ))


def render_research_diagnostics(data: dict[str, Any]) -> str:
    components = data.get("components", {})
    ordered = ("MTF_5M", "MTF_15M", "MTF_1H", "MTF_4H", "MTF_1D",
               "RELATIVE_STRENGTH", "BREADTH", "LEADERSHIP", "STABLECOINS")
    rows = []
    for name in ordered:
        value = components.get(name, {})
        rows.append((name, value.get("status", "UNKNOWN"),
                     value.get("coverage_count", 0),
                     _fmt_time(value.get("first_usable_at")),
                     _fmt_time(value.get("last_valid_at")),
                     value.get("warmup_remaining_per_slowest_symbol", "—"),
                     value.get("missing_reason") or "—"))
    summary = data.get("summary", {})
    return "\n".join((
        "Continuous Research Evidence diagnostics — read only",
        _table(("Component", "Status", "Coverage", "First", "Last", "Warmup", "Reason"), rows),
        f"Durable duplicates (symbol, as_of): {summary.get('duplicate_symbol_as_of_groups', 'unknown')}",
        "Historical warmup changes only future snapshots and preserves BACKFILLED provenance.",
    ))


def render_research_intelligence(data: dict[str, Any]) -> str:
    """Compact human view; --json remains the canonical machine-readable output."""
    symbol = data.get("symbol")
    heading = "Phase 9.5 research intelligence" + (f" — {symbol}" if symbol else "")
    count = data.get("observation_count")
    if count is None:
        for key in ("events", "entities", "unlocks", "documents", "facts"):
            if key in data:
                count = len(data.get(key) or ())
                break
    return "\n".join((
        heading,
        "Mode: RESEARCH/SHADOW ONLY",
        f"Records: {count if count is not None else ('available' if data.get('snapshot') else 0)}",
        f"As of: {_fmt_time(data.get('as_of'))}",
        "Financial path: ISOLATED",
    ))


def render_integrity(data: dict[str, Any]) -> str:
    return "\n".join((
        "Forward Trial Integrity",
        f"Status: {data.get('report_integrity_status', data.get('status'))}",
        f"Authoritative N: {data.get('authoritative_n')}",
        f"Computed from: {data.get('computed_from')}",
        f"Ledger sequence: {data.get('ledger_last_sequence')}",
        f"Ledger fingerprint: {_short(data.get('ledger_fingerprint'))}",
        f"Last confirmed/current/delta: {data.get('last_confirmed_n')} / {data.get('current_n')} / {data.get('delta')}",
        f"Collection allowed: {_fmt_bool(data.get('collection_allowed'))}",
        f"Reason: {data.get('reason') or '—'}",
    ))


def render_pump(data: dict[str, Any]) -> str:
    event = data.get("event") or {}
    return "\n".join((
        "Market expansion — RESEARCH/SHADOW ONLY",
        f"State: {data.get('state')}", f"Direction: {data.get('direction')}",
        f"Detected: {_fmt_time(event.get('detected_at') or data.get('as_of'))}",
        f"BTC 15m fraction: {event.get('btc_return_15m_fraction', 'n/a')}",
        f"ETH 15m fraction: {event.get('eth_return_15m_fraction', 'n/a')}",
        f"Breadth: {event.get('participating_count', 0)}/{event.get('configured_symbols', data.get('configured_symbols'))}",
        event.get("breadth_denominator_explanation") or data.get("denominator_warning", ""),
        "Pump is not a BUY signal and never opens a trade.",
    ))


def render_pump_history(data: dict[str, Any]) -> str:
    rows = [
        (_fmt_time(item.get("detected_at")), item.get("severity"), item.get("direction"),
         item.get("participating_count"), item.get("configured_symbols"),
         item.get("detection_latency_seconds"))
        for item in data.get("events", ())
    ]
    return "\n".join((
        "Point-in-time pump history — RESEARCH/SHADOW ONLY",
        f"Window: {_fmt_time(data.get('window_start'))} -> {_fmt_time(data.get('window_end'))}",
        _table(("Detected", "State", "Direction", "Part", "Universe", "Latency s"), rows),
    ))


def render_quality(data: dict[str, Any]) -> str:
    return "\n".join((
        "Decision quality — diagnostic only",
        f"State: {data.get('state', data.get('integrity_status', 'AVAILABLE'))}",
        f"Authoritative N: {data.get('authoritative_n', 'n/a')}",
        f"Counts: {data.get('quality_counts', data.get('legacy_process_quality_counts', {}))}",
        f"Matrix: {data.get('process_outcome_matrix', data.get('legacy_process_outcome_matrix', {}))}",
        data.get("old_unknown_root_cause", "Outcome never changes entry-time process classification."),
    ))


def render_coverage_explain(data: dict[str, Any]) -> str:
    rows = [
        (item["metric_name"], item["numerator"], item["denominator"],
         "n/a" if item.get("value_percent") is None else f"{float(item['value_percent']):.4f}%")
        for item in data.get("metrics", ())
    ]
    caveats = [f"{item['metric_name']}: {item['caveat']}" for item in data.get("metrics", ())]
    return "\n".join(("Coverage formulas", _table(("Metric", "Numerator", "Denominator", "Value"), rows), *caveats))


def render_daily_report(data: dict[str, Any]) -> str:
    forward = data.get("forward", {})
    integrity = data.get("integrity", {})
    market = data.get("market", {})
    return "\n".join((
        "Monster Daily Integrity Report",
        str(data.get("sample_status")),
        f"N authoritative / result rows: {forward.get('n_end')} / {forward.get('legacy_result_rows')}",
        f"Wins/losses/flats: {forward.get('wins')}/{forward.get('losses')}/{forward.get('flats')}",
        f"Net/gross/fees RUB: {forward.get('net_pnl_rub')} / {forward.get('gross_pnl_rub')} / {forward.get('fees_rub')}",
        f"Return fraction / percent: {forward.get('return_fraction')} / {forward.get('return_percent')}%",
        f"Integrity: {integrity.get('status')}",
        f"Market expansion: {market.get('state')} {market.get('direction')}",
        "This report is operational evidence, not a claim of proven edge.",
    ))


async def execute(args: argparse.Namespace, client: OperatorClient | None = None) -> Any:
    current = datetime.now(UTC)
    api = client or OperatorClient(args.url)
    if args.command == "status":
        return await status_snapshot(api, current)
    if args.command in {"n", "experiment"}:
        value = await api.get("/forward/operator-status", optional=True)
        value = value if value is not None else await _local_forward_snapshot()
        if args.command == "n":
            coverage = await api.get("/operator/coverage?window=all", optional=True)
            if coverage is None and isinstance(api, OperatorClient):
                coverage = await _local_coverage_snapshot("all")
            if coverage is not None:
                value = dict(value)
                value["live_coverage_percentage"] = _coverage_metric(
                    coverage["live_coverage_percentage"]
                )
                value["decision_coverage_percentage"] = coverage["decision"][
                    "coverage_percentage"
                ]
        return value
    if args.command == "sources":
        return sources_projection(await api.get("/intelligence/sources"))
    if args.command == "market":
        data = await api.get_many(("/market/status", "/market/multi-exchange/status"))
        return market_projection(
            data["/market/status"], data["/market/multi-exchange/status"], now=current
        )
    if args.command == "warnings":
        paths = (
            "/ready", "/runtime/status", "/market/status",
            "/market/multi-exchange/status", "/intelligence/status",
        )
        data = await api.get_many(paths)
        return warnings_projection(
            data["/ready"], data["/runtime/status"], data["/market/status"],
            data["/market/multi-exchange/status"], data["/intelligence/status"],
            now=current,
        )
    if args.command in {"funnel", "watchdog"}:
        window = getattr(args, "window", None) or "last_6h"
        value = await api.get(
            f"/operator/{args.command}?window={window}", optional=True
        )
        if value is not None:
            return value
        if args.command == "funnel":
            return await _local_funnel_snapshot(window)
        raise OperatorAPIError("Monster runtime API is required for live watchdog health")
    if args.command == "coverage":
        window = getattr(args, "window", None) or "all"
        value = await api.get(f"/operator/coverage?window={window}", optional=True)
        if value is not None:
            return value
        return await _local_coverage_snapshot(window)
    if args.command in {
        "integrity", "pump", "pump-history", "missed", "decision-quality",
        "forward-quality", "coverage-explain", "daily-report",
    }:
        return await api.get(f"/operator/{args.command}")
    if args.command in {"universe", "universe-audit"}:
        venues = args.venue or ["BINANCE"]
        pairs: list[tuple[str, str]] = [("venue", venue) for venue in venues]
        pairs.append(("market_type", args.market_type))
        if args.command == "universe":
            pairs.append(("selection", "UNION"))
            if args.quote:
                pairs.append(("quote_asset", args.quote.upper()))
            if args.as_of:
                pairs.append(("as_of", args.as_of))
                pairs.append(("knowledge_mode", args.knowledge_mode or "KNOWN_AT_TIME"))
                path = "/research/universe?" + str(httpx.QueryParams(pairs))
            else:
                path = "/research/universe/current?" + str(httpx.QueryParams(pairs))
        else:
            if not args.as_of:
                raise OperatorAPIError("universe-audit requires --as-of")
            pairs.extend((
                ("historical_as_of", args.as_of),
                ("current_as_of", args.current_as_of or current.isoformat()),
                ("knowledge_mode", args.knowledge_mode or "VALIDATED_HISTORICAL"),
            ))
            path = "/research/universe/audit?" + str(httpx.QueryParams(pairs))
        return await api.get(path)
    if args.command == "research-strategies":
        from pathlib import Path
        path = Path("artifacts/phase9_1_1/comparison.json")
        if not path.exists():
            raise OperatorAPIError("No saved strategy research comparison; explicit replay is required")
        return json.loads(path.read_text(encoding="utf-8"))
    if args.command in {"derivatives", "derivatives-coverage"}:
        if args.command == "derivatives-coverage":
            path = "/operator/derivatives-coverage"
        elif args.symbol:
            path = "/operator/derivatives/" + args.symbol.upper()
        else:
            path = "/operator/derivatives"
        value = await api.get(path, optional=True)
        if value is not None:
            return value
        from monster.derivatives.repository import FileDerivativesRepository
        report = FileDerivativesRepository().read_report()
        if report is None:
            raise OperatorAPIError("No saved derivatives pilot artifact")
        if args.command == "derivatives-coverage":
            return {
                "coverage": [item.model_dump(mode="json") for item in report.coverage],
                "capabilities": report.capabilities,
                "denominator_warning": "Coverage applies only to the explicitly requested bounded pilot window, not complete exchange history.",
            }
        if args.symbol:
            symbol = args.symbol.upper()
            result = next((item for item in report.snapshots if item.symbol.value == symbol), None)
            if result is None:
                raise OperatorAPIError(f"No derivatives snapshot for {symbol}")
            return result.model_dump(mode="json")
        return {
            "health": report.health.model_dump(mode="json"),
            "snapshots": [item.model_dump(mode="json") for item in report.snapshots],
            "report_fingerprint": report.report_fingerprint,
        }
    if args.command in {"timeframes", "market-context", "breadth", "stablecoins", "context-coverage"}:
        if args.command == "timeframes":
            if not args.symbol:
                raise OperatorAPIError("timeframes requires a symbol, e.g. BTC/USDT")
            path = "/operator/timeframes/" + args.symbol.upper()
        else:
            path = {
                "market-context": "/operator/market-context",
                "breadth": "/operator/market-breadth",
                "stablecoins": "/operator/stablecoins",
                "context-coverage": "/operator/context-coverage",
            }[args.command]
        value = await api.get(path, optional=True)
        if value is not None:
            return value
        from monster.market_context.repository import FileMarketContextRepository
        report = FileMarketContextRepository().read_report()
        if report is None:
            raise OperatorAPIError("No saved Phase 9.3 market-context artifact")
        if args.command == "timeframes":
            value = report.snapshot.multi_timeframes.get(args.symbol.upper())
            if value is None:
                raise OperatorAPIError(f"No timeframe context for {args.symbol.upper()}")
            return value.model_dump(mode="json")
        if args.command == "market-context":
            return report.snapshot.model_dump(mode="json")
        if args.command == "breadth":
            return report.snapshot.breadth.model_dump(mode="json")
        if args.command == "stablecoins":
            return report.snapshot.stablecoins.model_dump(mode="json")
        return {
            "coverage": [item.model_dump(mode="json") for item in report.coverage],
            "denominator_warning": "Ratios cover only the bounded pilot period; breadth denominators are valid symbols at as_of.",
        }
    if args.command in {"research-evidence", "research-coverage", "research-overlap",
                        "research-diagnostics"}:
        if args.command == "research-evidence":
            path = "/operator/research-evidence"
        elif args.command == "research-diagnostics":
            path = "/operator/research-diagnostics"
        else:
            window = args.window or "all"
            path = ("/operator/research-evidence-coverage" if args.command == "research-coverage"
                    else "/operator/research-overlap") + f"?window={window}"
        value = await api.get(path, optional=True)
        if value is not None:
            return value
        return await _local_research_evidence_snapshot(args.command, args.window or "all")
    if args.command in {"onchain", "whales", "events", "influence",
                        "tokenomics", "whitepaper"}:
        if args.command != "events" and not args.symbol:
            raise OperatorAPIError(f"{args.command} requires a symbol, e.g. BTC/USDT")
        path = f"/operator/{args.command}"
        if args.symbol:
            path += "/" + args.symbol.upper()
        value = await api.get(path, optional=True)
        if value is None:
            raise OperatorAPIError(
                "Phase 9.5 API is code-ready; production restart and migration are operator-controlled"
            )
        return value
    raise AssertionError("unreachable")


async def _local_forward_snapshot() -> dict[str, Any]:
    """Read PostgreSQL when a currently running older API lacks the UX route."""
    from monster.common.config import get_settings
    from monster.operator import forward_operator_snapshot
    from monster.storage.database import create_database_engine, create_session_factory
    from monster.storage.forward import SQLAlchemyForwardRepository

    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    try:
        return await forward_operator_snapshot(
            SQLAlchemyForwardRepository(create_session_factory(engine))
        )
    finally:
        await engine.dispose()


async def _local_funnel_snapshot(window: str) -> dict[str, Any]:
    """Read indexed PostgreSQL audit when the runtime HTTP route is unavailable."""
    from monster.common.config import get_settings
    from monster.observability.service import DecisionFunnelService
    from monster.storage.database import create_database_engine, create_session_factory
    from monster.storage.forward import SQLAlchemyForwardRepository
    from monster.storage.funnel import SQLAlchemyFunnelEventRepository
    from monster.storage.runtime import SQLAlchemyRuntimeRepository

    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    try:
        sessions = create_session_factory(engine)
        runtime = await SQLAlchemyRuntimeRepository(sessions).latest_session()
        value = await DecisionFunnelService(
            SQLAlchemyFunnelEventRepository(sessions),
            SQLAlchemyForwardRepository(sessions),
        ).snapshot(
            now=datetime.now(UTC),
            runtime_started_at=runtime.get("started_at") if runtime else None,
            selected_window=window,
        )
        return value.model_dump(mode="json")
    finally:
        await engine.dispose()


async def _local_coverage_snapshot(window: str) -> dict[str, Any]:
    """Read existing immutable telemetry; never starts or mutates runtime."""
    from monster.common.config import get_settings
    from monster.observability.coverage import ForwardCoverageService
    from monster.storage.coverage import SQLAlchemyCoverageEvidenceRepository
    from monster.storage.database import create_database_engine, create_session_factory
    from monster.storage.forward import SQLAlchemyForwardRepository
    from monster.storage.funnel import SQLAlchemyFunnelEventRepository

    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    try:
        sessions = create_session_factory(engine)
        value = await ForwardCoverageService(
            SQLAlchemyCoverageEvidenceRepository(sessions),
            SQLAlchemyFunnelEventRepository(sessions),
            SQLAlchemyForwardRepository(sessions),
        ).snapshot(now=datetime.now(UTC), window=window)
        return value.model_dump(mode="json")
    finally:
        await engine.dispose()


async def _local_research_evidence_snapshot(command: str, window: str) -> dict[str, Any]:
    """Read Phase 9.4.1 tables while the pre-9.4.1 process remains live."""
    from monster.common.config import get_settings
    from monster.research_evidence.coverage import ResearchCoverageService
    from monster.storage.database import create_database_engine, create_session_factory
    from monster.storage.research_evidence import SQLAlchemyResearchEvidenceRepository

    settings = get_settings(); engine = create_database_engine(settings.database_url)
    try:
        repository = SQLAlchemyResearchEvidenceRepository(create_session_factory(engine))
        summary = await repository.snapshot_summary()
        if command == "research-evidence":
            return {"collector": {"health": "STOPPED", "running": False,
                    "activation": "CODE_READY_RESTART_REQUIRED",
                    "affects_financial_readiness": False, "gpu_enabled": False},
                    **summary, "financially_isolated": True}
        if command == "research-diagnostics":
            from monster.research_evidence.diagnostics import ResearchDiagnosticsService
            return await ResearchDiagnosticsService(
                repository, configured_symbols=len(settings.market_symbols)
            ).snapshot(now=datetime.now(UTC))
        value = await ResearchCoverageService(
            repository, configured_symbols=len(settings.market_symbols)
        ).snapshot(now=datetime.now(UTC), window=window)
        if command == "research-coverage":
            return value
        return {key: value[key] for key in (
            "window", "expected_symbol_minutes", "fully_evaluable_symbol_minutes",
            "joint_evaluable_percentage", "first_fully_evaluable_timestamp",
            "last_fully_evaluable_timestamp",
            "longest_continuous_fully_evaluable_window_minutes",
            "missing_component_breakdown", "strategy_evaluable", "strategy_readiness",
            "denominator_explanation")}
    finally:
        await engine.dispose()


RENDERERS: dict[str, Callable[[Any], str]] = {
    "status": render_status,
    "n": render_n,
    "experiment": render_experiment,
    "sources": render_sources,
    "market": render_market,
    "warnings": render_warnings,
    "funnel": render_funnel,
    "watchdog": render_watchdog,
    "coverage": render_coverage,
    "universe": render_universe,
    "universe-audit": render_universe_audit,
    "research-strategies": lambda data: render_research_strategies(data),
    "derivatives": render_derivatives,
    "derivatives-coverage": render_derivatives_coverage,
    "timeframes": render_timeframes,
    "market-context": render_market_context,
    "breadth": render_breadth,
    "stablecoins": render_stablecoins,
    "context-coverage": render_context_coverage,
    "research-evidence": render_research_evidence,
    "research-coverage": render_research_coverage,
    "research-overlap": render_research_overlap,
    "research-diagnostics": render_research_diagnostics,
    "onchain": render_research_intelligence,
    "whales": render_research_intelligence,
    "events": render_research_intelligence,
    "influence": render_research_intelligence,
    "tokenomics": render_research_intelligence,
    "whitepaper": render_research_intelligence,
    "integrity": render_integrity,
    "pump": render_pump,
    "pump-history": render_pump_history,
    "missed": lambda data: render_quality(data),
    "decision-quality": render_quality,
    "forward-quality": render_quality,
    "coverage-explain": render_coverage_explain,
    "daily-report": render_daily_report,
}


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        result = asyncio.run(execute(args))
    except OperatorAPIError as exc:
        print(f"Monster operator command failed: {exc}", file=sys.stderr)
        return 1
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    else:
        print(RENDERERS[args.command](result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
