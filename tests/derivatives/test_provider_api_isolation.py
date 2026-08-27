from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from monster.api.app import create_app
from monster.common.config import Settings
from monster.common.fingerprint import fingerprint
from monster.derivatives.models import DerivativesConfig, DerivativesPilotReport
from monster.derivatives.provider import PublicDerivativesProvider
from monster.derivatives.repository import FileDerivativesRepository, ImmutableArtifactError
from monster.derivatives.service import DerivativesService
from monster.market.models import Symbol
from monster.market.repository import InMemoryCandleRepository
from tests.derivatives.helpers import NOW, complete_evidence, funding
from tests.features.helpers import make_feature_candles
from tests.helpers import FakeProvider
from monster.universe.models import Venue


def response_payload(request):
    path = request.url.path
    query = request.url.params
    now_ms = int(NOW.timestamp() * 1000)
    if path == "/fapi/v1/premiumIndex":
        return [{"symbol": "BTCUSDT", "lastFundingRate": "0.0001", "nextFundingTime": now_ms+28800000, "time": now_ms, "markPrice": "100.1"}]
    if path == "/api/v3/ticker/price":
        return [{"symbol": "BTCUSDT", "price": "100"}]
    if path == "/v5/market/tickers" and query["category"] == "linear":
        return {"retCode": 0, "time": now_ms, "result": {"list": [{"symbol": "BTCUSDT", "fundingRate": "0.0001", "nextFundingTime": str(now_ms+28800000), "openInterest": "10", "openInterestValue": "1000", "markPrice": "100.2"}]}}
    if path == "/v5/market/tickers":
        return {"retCode": 0, "time": now_ms, "result": {"list": [{"symbol": "BTCUSDT", "lastPrice": "100"}]}}
    if path == "/fapi/v1/fundingRate":
        return [{"fundingRate": "0.0001", "fundingTime": now_ms-28800000}]
    if path == "/futures/data/openInterestHist":
        return [{"sumOpenInterest": "10", "sumOpenInterestValue": "1000", "timestamp": now_ms-300000}]
    if path == "/fapi/v1/openInterest":
        return {"symbol": "BTCUSDT", "openInterest": "11", "time": now_ms}
    if path == "/v5/market/funding/history":
        return {"retCode": 0, "result": {"list": [{"fundingRate": "0.0001", "fundingRateTimestamp": str(now_ms-28800000)}]}}
    if path == "/v5/market/open-interest":
        return {"retCode": 0, "result": {"list": [{"openInterest": "9", "timestamp": str(now_ms-300000)}]}}
    raise AssertionError(path)


async def test_public_provider_is_get_only_unsigned_bounded_and_has_partial_liquidations():
    requests = []
    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=response_payload(request), request=request)
    provider = PublicDerivativesProvider(transport=httpx.MockTransport(handler), clock=lambda: NOW)
    result = await provider.collect((Symbol.BTC_USDT,))
    assert result.request_count == len(requests) == 9
    assert all(item.method == "GET" for item in requests)
    assert all("signature" not in str(item.url).lower() for item in requests)
    assert all("x-mbx-apikey" not in item.headers for item in requests)
    assert result.capabilities["BINANCE"]["liquidations"].startswith("PARTIAL")
    assert result.capabilities["BYBIT"]["trading"] == "FORBIDDEN_NOT_IMPLEMENTED"
    assert not result.errors


async def test_exchange_outage_is_contained_as_provider_errors():
    transport = httpx.MockTransport(lambda request: httpx.Response(503, request=request))
    result = await PublicDerivativesProvider(
        DerivativesConfig(max_requests=30), transport=transport, clock=lambda: NOW
    ).collect((Symbol.BTC_USDT,))
    assert not result.observations
    assert result.errors
    assert result.request_count <= 30


def test_append_only_artifact_repository_deduplicates_and_refuses_overwrite(tmp_path):
    store = FileDerivativesRepository(tmp_path / "phase9_2")
    store.write_manifest_new({"phase": "9.2"})
    with pytest.raises(ImmutableArtifactError):
        store.write_manifest_new({"phase": "changed"})
    value = funding()
    assert store.append_observations((value,)) == 1
    assert store.append_observations((value,)) == 0
    assert len(store.observations_path.read_text().splitlines()) == 1


def test_no_financial_component_imports_derivatives_and_no_capability_exists():
    root = Path(__file__).parents[2] / "src" / "monster"
    for folder in ("decision", "scanner", "risk", "paper", "forward"):
        content = "\n".join(path.read_text(encoding="utf-8") for path in (root/folder).glob("*.py"))
        assert "monster.derivatives" not in content
    provider = (root / "derivatives" / "provider.py").read_text(encoding="utf-8").lower()
    for forbidden in ("api_key", "secret", "signature", "create_order", "place_order", "position/list"):
        assert forbidden not in provider


async def test_derivatives_outage_does_not_block_financial_readiness(tmp_path):
    current = datetime.now(UTC)
    repository = InMemoryCandleRepository()
    for symbol in Symbol:
        for candle in make_feature_candles(61, symbol=symbol, start=current-timedelta(minutes=61)):
            await repository.upsert(candle.model_copy(update={"received_at": current}))
    provider = FakeProvider(); provider.connected = True
    app = create_app(
        Settings(database_required=True, market_data_enabled=False),
        provider=provider, repository=repository,
        derivatives_repository=FileDerivativesRepository(tmp_path / "missing"),
    )
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            payload = (await client.get("/ready")).json()
    assert payload["ready"] is True
    assert payload["derivatives_shadow"]["state"] == "UNAVAILABLE"
    assert payload["derivatives_shadow"]["affects_financial_readiness"] is False
    assert not any("derivative" in reason.lower() for reason in payload["reasons"])


def make_report():
    config = DerivativesConfig(); service = DerivativesService(config)
    for venue in Venue: service.ingest_many(complete_evidence(venue))
    snapshots = (service.snapshot(Symbol.BTC_USDT, as_of=NOW),)
    values = dict(
        phase="9.2", mode="RESEARCH_SHADOW_ONLY",
        started_at=NOW-timedelta(seconds=1), completed_at=NOW,
        symbols=(Symbol.BTC_USDT,), request_count=9, provider_errors=(),
        capabilities={"BINANCE": {"funding": "AVAILABLE"}, "BYBIT": {"funding": "AVAILABLE"}},
        observations=tuple(item.model_dump(mode="json") for item in service.observations),
        snapshots=snapshots,
        coverage=service.coverage(start=NOW-timedelta(days=2), end=NOW, symbols=(Symbol.BTC_USDT,)),
        health=service.health(as_of=NOW), resource={"runtime_seconds": 1},
        config=config, config_fingerprint=config.config_fingerprint,
    )
    return DerivativesPilotReport(**values, report_fingerprint=fingerprint(values))


async def test_read_only_derivatives_api_and_symbol_projection(tmp_path):
    store = FileDerivativesRepository(tmp_path / "phase9_2")
    store.write_report_new(make_report())
    app = create_app(
        Settings(database_required=False, market_data_enabled=False),
        provider=FakeProvider(), derivatives_repository=store,
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        all_values = await client.get("/operator/derivatives")
        btc = await client.get("/operator/derivatives/BTC/USDT")
        coverage = await client.get("/operator/derivatives-coverage")
    assert all_values.status_code == btc.status_code == coverage.status_code == 200
    assert btc.json()["symbol"] == "BTC/USDT"
    assert "denominator_warning" in coverage.json()
