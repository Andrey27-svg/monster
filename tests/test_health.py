import httpx

from monster.api.app import create_app
from monster.common.config import Settings


async def test_health_endpoint() -> None:
    app = create_app(Settings(database_required=False, market_data_enabled=False))
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
