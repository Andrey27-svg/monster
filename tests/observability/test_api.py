from __future__ import annotations

import httpx
import pytest
from datetime import timedelta

from monster.api.app import create_app
from monster.common.config import Settings
from monster.forward.repository import InMemoryForwardRepository
from monster.forward.service import ForwardValidationService
from monster.observability.repository import InMemoryFunnelEventRepository
from monster.observability.coverage_models import RuntimeSessionEvidence, RuntimeTransitionEvidence
from monster.observability.coverage_repository import InMemoryCoverageEvidenceRepository
from monster.runtime.models import RuntimeState
from tests.forward.test_storage_api import make_experiment
from tests.forward.test_service import T0
from tests.observability.test_funnel import event


@pytest.mark.asyncio
async def test_funnel_and_watchdog_api_are_get_only_machine_readable():
    forward = InMemoryForwardRepository()
    await make_experiment(ForwardValidationService(forward))
    app = create_app(
        Settings(
            database_required=False,
            market_data_enabled=False,
            multi_exchange_enabled=False,
            regime_enabled=False,
            intelligence_enabled=False,
            autopsy_enabled=False,
            forward_validation_enabled=False,
        ),
        forward_repository=forward,
        funnel_repository=InMemoryFunnelEventRepository((event(),)),
        coverage_repository=InMemoryCoverageEvidenceRepository(
            sessions=(RuntimeSessionEvidence(
                session_id="s1", started_at=T0,
                last_heartbeat=T0 + timedelta(hours=1),
                ended_at=T0 + timedelta(hours=1), clean_shutdown=True,
                startup_mode="CLEAN_RESTART",
            ),),
            transitions=(RuntimeTransitionEvidence(
                session_id="s1", state=RuntimeState.LIVE.value, occurred_at=T0,
            ),),
        ),
    )
    before = dict(forward.experiments)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            funnel = await client.get("/operator/funnel", params={"window": "last_24h"})
            watchdog = await client.get("/operator/watchdog")
            coverage = await client.get("/operator/coverage", params={"window": "all"})
            assert funnel.status_code == watchdog.status_code == coverage.status_code == 200
            assert funnel.json()["selected_window"] == "last_24h"
            assert "decision_evaluations" in funnel.json()["windows"]["last_24h"]
            assert watchdog.json()["verdict"] in {
                "DEGRADED", "PIPELINE_STALLED", "INSUFFICIENT_DATA"
            }
            assert coverage.json()["live_seconds"]["value"] == 3600
            assert coverage.json()["provenance"][0]["mode"] == "LIVE_OBSERVED"
            assert (await client.post("/operator/funnel")).status_code == 405
            assert (await client.post("/operator/watchdog")).status_code == 405
            assert (await client.post("/operator/coverage")).status_code == 405
    assert forward.experiments == before
