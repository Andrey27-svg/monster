from __future__ import annotations

from fastapi.testclient import TestClient

from monster.agents.models import EvidenceKind
from monster.agents.provider import DeterministicAgentModelProvider
from monster.agents.repository import InMemoryAgentResearchRepository
from monster.agents.sandbox import AgentSandbox
from monster.api.app import create_app
from monster.common.config import Settings

from tests.agents.helpers import bundle, item


async def test_read_only_agent_api_and_separate_readiness():
    repository = InMemoryAgentResearchRepository()
    result = await AgentSandbox(DeterministicAgentModelProvider(), repository).run(
        bundle(item(EvidenceKind.MARKET, "market", stance="BULL"))
    )
    app = create_app(
        Settings(database_required=False, market_data_enabled=False, intelligence_enabled=False),
        agent_repository=repository,
    )
    with TestClient(app) as client:
        status = client.get("/agents/status")
        assert status.status_code == 200
        assert status.json()["state"] == "PROVIDER_DISABLED"
        assert status.json()["provider"] == "disabled"
        assert status.json()["external_calls"] == 0
        assert status.json()["estimated_cost"] == "0"
        assert status.json()["automatic_calls"] is False
        assert status.json()["affects_financial_readiness"] is False
        assert len(client.get("/agents/runs").json()) == 1
        assert len(client.get(f"/agents/runs/{result.run.run_id}/opinions").json()) == 6
        assert client.get(f"/agents/runs/{result.run.run_id}/conclusion").json()["executable_action"] is None
        usage = client.get("/agents/usage").json()
        assert usage["requests"] == 6
        assert client.post("/agents/runs").status_code == 405
        ready = client.get("/ready").json()
        assert ready["agent_sandbox"]["affects_financial_readiness"] is False
        assert ready["agent_sandbox"]["state"] == "PROVIDER_DISABLED"
        assert not any("agent" in reason.lower() for reason in ready["reasons"])
