from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from monster.cli import (
    DEFAULT_URL,
    OperatorAPIError,
    OperatorClient,
    execute,
    main,
    parser,
    render_experiment,
    render_coverage,
    render_funnel,
    render_n,
    render_research_strategies,
    render_sources,
    render_status,
    render_warnings,
    render_watchdog,
    sources_projection,
    status_snapshot,
)
from monster.operator import market_projection, warnings_projection


NOW = datetime(2026, 8, 13, 12, tzinfo=UTC)


def ready(*, value=True, database=True, reasons=(), warnings=()):
    return {
        "ready": value,
        "database_available": database,
        "reasons": list(reasons),
        "warnings": list(warnings),
    }


def runtime(state="LIVE", *, risk=True):
    return {
        "runtime_state": state,
        "started_at": (NOW - timedelta(hours=2)).isoformat(),
        "last_heartbeat": NOW.isoformat(),
        "live_ready": state == "LIVE",
        "new_risk_allowed": risk,
        "warnings": [],
    }


def market(*, stale_candle=(), stale_trade=()):
    return {
        "connection_status": "connected",
        "symbols": {
            symbol: {
                "last_market_update": {"received_at": (NOW - timedelta(seconds=index + 1)).isoformat()},
                "candle_fresh": symbol not in stale_candle,
                "trade_stream_fresh": symbol not in stale_trade,
                "gap_reason": None,
            }
            for index, symbol in enumerate(("BTC/USDT", "ETH/USDT", "SOL/USDT"))
        },
    }


def venues(binance="HEALTHY", bybit="HEALTHY"):
    return {
        "venues": {
            "BINANCE": {"state": binance, "connected": binance != "DISCONNECTED", "reasons": []},
            "BYBIT": {"state": bybit, "connected": bybit != "DISCONNECTED", "reasons": []},
        }
    }


def intelligence(state="HEALTHY"):
    return {"state": state, "enabled_sources": 3, "warnings": []}


class FakeClient:
    def __init__(self, values):
        self.values = values
        self.requests: list[tuple[str, str]] = []

    async def get(self, path, *, optional=False):
        self.requests.append(("GET", path))
        if optional and path not in self.values:
            return None
        return self.values[path]

    async def get_many(self, paths):
        values = [await self.get(path) for path in paths]
        return dict(zip(paths, values, strict=True))


def status_values(*, state="LIVE", readiness=True, database=True, provider="PROVIDER_DISABLED"):
    return {
        "/ready": ready(value=readiness, database=database),
        "/runtime/status": runtime(state, risk=readiness),
        "/market/status": market(),
        "/market/multi-exchange/status": venues(),
        "/intelligence/status": intelligence(),
        "/agents/status": {"state": provider},
    }


@pytest.mark.asyncio
async def test_status_live_and_provider_disabled_does_not_change_financial_readiness():
    client = FakeClient(status_values())
    value = await status_snapshot(client, NOW)
    assert value["monster"] == "LIVE"
    assert value["agent_sandbox"] == "PROVIDER_DISABLED"
    assert value["financial_readiness"] is True
    assert value["new_risk_allowed"] is True
    assert "Monster: LIVE" in render_status(value)


@pytest.mark.asyncio
async def test_status_degraded_and_database_unavailable():
    client = FakeClient(status_values(state="DEGRADED", readiness=False, database=False))
    value = await status_snapshot(client, NOW)
    assert value["monster"] == "DEGRADED"
    assert value["database"] == "FAIL"
    assert value["financial_readiness"] is False


@pytest.mark.asyncio
async def test_status_reports_database_failure_when_other_components_are_unavailable():
    client = FakeClient({
        "/ready": ready(value=False, database=False, reasons=("database_unavailable",)),
    })
    value = await status_snapshot(client, NOW)
    assert value["database"] == "FAIL"
    assert value["monster"] == "UNKNOWN"
    assert value["agent_sandbox"] == "ERROR"


def experiment_snapshot(completed=0, open_trades=0):
    return {
        "experiment_id": "865af814-d8c4-5024-8758-fc0c76d6b689",
        "name": "phase8.6-forward-baseline-v1-20260811",
        "state": "COLLECTING",
        "sealed_at": NOW.isoformat(),
        "baseline_fingerprint": "a" * 64,
        "financial_config_fingerprint": "b" * 64,
        "experiment_fingerprint": "c" * 64,
        "candidates": completed + open_trades,
        "eligible": completed + open_trades,
        "enrolled": completed + open_trades,
        "open_trades": open_trades,
        "completed_trades": completed,
        "autopsied": completed,
        "pending_autopsy": 0,
        "failed_autopsy": 0,
        "sample_warning": "No completed forward trades yet." if not completed else "preliminary",
        "milestones_reached": [10] if completed >= 10 else [],
        "milestone_targets": [10, 30, 50, 100],
        "next_milestone": 10 if completed < 10 else 30,
    }


def test_n_zero_n_positive_and_open_trade_rendering():
    empty = render_n(experiment_snapshot())
    positive = render_n(experiment_snapshot(completed=12, open_trades=1))
    assert "N completed: 0" in empty
    assert "No completed forward trades yet." in empty
    assert "N completed: 12" in positive
    assert "Open trades: 1" in positive
    assert "Next milestone: 30" in positive
    assert "Baseline fingerprint: aaaaaaaaaaaa…aaaa" in render_experiment(experiment_snapshot())


def test_source_healthy_degraded_and_failed_summary():
    values = sources_projection([
        {"name": "Official", "enabled": True, "health": {"state": "HEALTHY"}, "documents_collected": 2},
        {"name": "Media", "enabled": True, "health": {"state": "DEGRADED", "detail": "timeout"}},
        {"name": "Unavailable", "enabled": False, "health": {"state": "UNAVAILABLE"}},
    ])
    assert values["healthy"] == values["degraded"] == values["failed"] == 1
    text = render_sources(values)
    assert "Official" in text and "timeout" in text


def test_stale_candles_and_trades_are_separate():
    value = market_projection(
        market(stale_candle=("SOL/USDT",), stale_trade=("ETH/USDT",)),
        venues(binance="DEGRADED"),
        now=NOW,
    )
    assert value["stale_candles"] == ["SOL/USDT"]
    assert value["stale_trades"] == ["ETH/USDT"]
    assert value["binance_health"] == "WARN"


def test_recovered_venues_with_historical_counters_are_ok_in_cli():
    recovered = venues()
    for venue in recovered["venues"].values():
        venue.update({
            "rest_errors": 2330,
            "websocket_reconnects": 204,
            "recent_rest_error": False,
            "active_continuity_gap": False,
        })

    value = market_projection(market(), recovered, now=NOW)

    assert value["binance_health"] == "OK"
    assert value["bybit_health"] == "OK"


def test_warnings_blocking_and_nonblocking():
    values = warnings_projection(
        ready(value=False, reasons=("stale_closed_candles:SOL/USDT",), warnings=("stale_trade_data:ETH/USDT",)),
        runtime("DEGRADED", risk=False),
        market(stale_candle=("SOL/USDT",), stale_trade=("ETH/USDT",)),
        venues(), intelligence(), now=NOW,
    )
    assert any(item["blocks_financial_readiness"] for item in values)
    assert any(not item["blocks_financial_readiness"] for item in values)
    text = render_warnings(values)
    assert "YES" in text and "NO" in text


@pytest.mark.asyncio
async def test_cli_uses_only_get_and_never_calls_agent_provider():
    client = FakeClient(status_values())
    args = SimpleNamespace(command="status", url="http://test", as_json=False)
    await execute(args, client)
    assert client.requests
    assert {method for method, _ in client.requests} == {"GET"}
    assert all("agents/runs" not in path for _, path in client.requests)


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ("funnel", "watchdog"))
async def test_diagnostic_cli_is_get_only_and_supports_json_payload(command):
    payload = {"selected_window": "last_6h"} if command == "funnel" else {"verdict": "PIPELINE_ACTIVE"}
    client = FakeClient({f"/operator/{command}?window=last_6h": payload})
    args = SimpleNamespace(command=command, url="http://test", as_json=True, window="last_6h")
    assert await execute(args, client) == payload
    assert client.requests == [("GET", f"/operator/{command}?window=last_6h")]


def test_funnel_and_watchdog_human_rendering():
    metric = {"value": 0, "availability": "AVAILABLE", "source": "audit"}
    window = {
        name: dict(metric)
        for name in (
            "market_evaluations", "scanner_evaluations", "scanner_interesting",
            "decision_evaluations", "near_misses", "open_long_candidates",
            "risk_evaluated", "risk_approved", "risk_reduced", "risk_rejected",
            "paper_order_attempts", "paper_opened", "forward_eligible",
            "forward_enrolled", "completed",
        )
    }
    window["top_rejection_reasons"] = [{
        "reason_code": "momentum_not_confirmed", "count": 2,
        "percentage_of_evaluations": 50.0,
    }]
    funnel_text = render_funnel({
        "selected_window": "last_6h", "windows": {"last_6h": window},
        "last_decision_evaluation_at": NOW.isoformat(), "last_candidate_at": None,
        "warnings": [],
    })
    assert "Decision Funnel" in funnel_text and "momentum_not_confirmed" in funnel_text
    watchdog_text = render_watchdog({
        "runtime": "LIVE", "database": "OK", "market": "ACTIVE",
        "candles": "FRESH", "features": "FRESH", "scanner": "ACTIVE",
        "decision_engine": "ACTIVE", "risk_engine": "IDLE",
        "forward_enrollment": "AVAILABLE", "experiment_state": "COLLECTING",
        "completed_trades": 0, "last_decision_evaluation_at": NOW.isoformat(),
        "last_candidate_at": None, "verdict": "PIPELINE_ACTIVE",
        "diagnosis_code": "NO_ENTRY_CONDITIONS", "explanation": "normal",
    })
    assert "Monster Watchdog" in watchdog_text and "PIPELINE_ACTIVE" in watchdog_text


def test_json_output(monkeypatch, capsys):
    async def fake_execute(args, client=None):
        return {"monster": "LIVE", "financial_readiness": True}

    monkeypatch.setattr("monster.cli.execute", fake_execute)
    assert main(("status", "--json")) == 0
    value = json.loads(capsys.readouterr().out)
    assert value == {"monster": "LIVE", "financial_readiness": True}


def test_operator_client_exposes_no_mutation_methods():
    client = OperatorClient("http://127.0.0.1:8000")
    assert hasattr(client, "get")
    assert not hasattr(client, "post")
    assert not hasattr(client, "put")
    assert not hasattr(client, "delete")


def test_coverage_json_and_human_output(monkeypatch, capsys):
    payload = {
        "window": "all", "calendar_seconds": 3600,
        "live_seconds": {"value": 1800, "availability": "AVAILABLE"},
        "financial_ready_seconds": {"value": 1740, "availability": "AVAILABLE"},
        "offline_seconds": {"value": 1800, "availability": "AVAILABLE"},
        "live_coverage_percentage": {"value": 50, "availability": "AVAILABLE"},
        "financial_ready_coverage_percentage": {"value": 48.3333, "availability": "AVAILABLE"},
        "decision": {"coverage_percentage": 99.4, "expected_cycles": 30, "complete_cycles": 29, "partial_cycles": 1, "missed_live_cycles": 1},
        "completed_trades": 0, "open_trades": 0, "coverage_quality": "LIMITED",
        "quality_reason": "limited hours", "provenance": [
            {"mode": "LIVE_OBSERVED", "events": 348},
            {"mode": "BACKFILLED", "events": 60},
            {"mode": "RECONSTRUCTED", "events": 0},
        ],
        "utc_hours": [{"label": "UTC 00", "calendar_seconds": 3600, "coverage_percentage": 50}],
    }
    assert "Phase 8.6 Coverage" in render_coverage(payload)

    async def fake_execute(args, client=None):
        return payload

    monkeypatch.setattr("monster.cli.execute", fake_execute)
    assert main(("coverage", "--json")) == 0
    assert json.loads(capsys.readouterr().out)["coverage_quality"] == "LIMITED"


@pytest.mark.asyncio
async def test_local_operator_client_does_not_trust_proxy_environment(monkeypatch):
    captured: dict[str, object] = {}

    class RecordingClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def get(self, url):
            request = httpx.Request("GET", str(captured["base_url"]) + url)
            return httpx.Response(200, json={"ready": True}, request=request)

    monkeypatch.setattr("monster.cli.httpx.AsyncClient", RecordingClient)

    response = await OperatorClient("http://127.0.0.1:8000").get("/ready")

    assert response == {"ready": True}
    assert captured["trust_env"] is False


def test_operator_default_url_is_ipv4_loopback():
    assert DEFAULT_URL == "http://127.0.0.1:8000"
    assert parser().parse_args(("status",)).url == DEFAULT_URL


@pytest.mark.asyncio
async def test_status_and_market_use_same_proxy_isolated_operator_client():
    responses = status_values()
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.path)
        return httpx.Response(200, json=responses[request.url.path])

    client = OperatorClient(DEFAULT_URL, transport=httpx.MockTransport(handler))
    status = await execute(SimpleNamespace(command="status", url=DEFAULT_URL), client)
    market_value = await execute(SimpleNamespace(command="market", url=DEFAULT_URL), client)

    assert status["financial_readiness"] is True
    assert market_value["binance_health"] == "OK"
    assert requested.count("/market/status") == 2
    assert "/market/multi-exchange/status" in requested


@pytest.mark.asyncio
async def test_operator_http_error_preserves_url_status_and_body():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="local gateway rejected request")

    client = OperatorClient(DEFAULT_URL, transport=httpx.MockTransport(handler))
    with pytest.raises(OperatorAPIError) as error:
        await client.get("/market/status")
    message = str(error.value)
    assert f"{DEFAULT_URL}/market/status" in message
    assert "HTTP 502" in message
    assert "local gateway rejected request" in message


@pytest.mark.asyncio
async def test_optional_request_does_not_mask_transport_failure():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = OperatorClient(DEFAULT_URL, transport=httpx.MockTransport(handler))
    with pytest.raises(OperatorAPIError, match="connection refused"):
        await client.get("/market/status", optional=True)


@pytest.mark.asyncio
async def test_strategy_research_cli_reads_saved_artifact_without_api(tmp_path, monkeypatch):
    artifact = tmp_path / "artifacts" / "phase9_1_1" / "comparison.json"
    artifact.parent.mkdir(parents=True)
    payload = {
        "comparison": {
            "manifest": {"dataset_start": "2026-07-09", "dataset_end": "2026-08-08"},
            "reports": [{
                "strategy_id": "trend-following-v1",
                "metrics": {
                    "closed_trades": 3, "return_pct": "0.01",
                    "net_expectancy_after_costs_rub": "0.2",
                    "profit_factor": "1.1", "max_drawdown_pct": "0.02",
                },
                "verdict": "MIXED",
            }],
        }
    }
    artifact.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    client = FakeClient({})
    args = SimpleNamespace(command="research-strategies", url="http://test", as_json=False)

    result = await execute(args, client)

    assert result == payload
    assert client.requests == []
    assert "exploratory only" in render_research_strategies(result)
