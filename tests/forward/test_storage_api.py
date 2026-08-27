from __future__ import annotations

from datetime import timedelta

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from monster.api.app import create_app
from monster.common.config import Settings
from monster.forward.models import ExperimentState
from monster.forward.repository import InMemoryForwardRepository
from monster.forward.service import ForwardValidationService
from monster.market.models import Symbol
from monster.storage.database import Base
from monster.storage.forward import SQLAlchemyForwardRepository
from tests.forward.test_service import T0, candidate, components, snapshot


async def make_experiment(service):
    value = await service.create_experiment(
        name="stored", account_id="default", universe=tuple(Symbol), venues=("BINANCE_SPOT",),
        component_fingerprints=components(), baseline_version="baseline-v1",
        risk_version="risk-v1", code_version="test", schema_version="0019", created_at=T0,
    )
    await service.transition(value.experiment_id, ExperimentState.SEALED, at=T0, current_config_fingerprint="0" * 64)
    return await service.transition(value.experiment_id, ExperimentState.COLLECTING, at=T0, current_config_fingerprint="0" * 64)


@pytest.mark.asyncio
async def test_sql_repository_roundtrip_and_immutable_identity(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'forward.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    repository = SQLAlchemyForwardRepository(async_sessionmaker(engine, expire_on_commit=False))
    service = ForwardValidationService(repository)
    experiment = await make_experiment(service)
    enrollment = await service.enroll_candidate(
        experiment.experiment_id, candidate(), snapshot(), current_config_fingerprint="0" * 64
    )
    assert await repository.get_enrollment(enrollment.enrollment_id) == enrollment
    assert (await repository.latest_experiment(experiment.experiment_id)).state is ExperimentState.COLLECTING
    with pytest.raises(ValueError, match="immutable"):
        await repository.save_enrollment(enrollment.model_copy(update={"trade_id": "changed"}))
    await engine.dispose()


@pytest.mark.asyncio
async def test_forward_api_is_read_only_and_machine_readable():
    repository = InMemoryForwardRepository()
    service = ForwardValidationService(repository)
    experiment = await make_experiment(service)
    settings = Settings(
        database_required=False, market_data_enabled=False, multi_exchange_enabled=False,
        regime_enabled=False, intelligence_enabled=False, autopsy_enabled=False,
        forward_validation_enabled=True,
    )
    app = create_app(settings, forward_repository=repository)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            status = await client.get("/forward/status", params={"experiment_id": experiment.experiment_id})
            report = await client.get("/forward/report", params={"experiment_id": experiment.experiment_id})
            trades = await client.get("/forward/trades", params={"experiment_id": experiment.experiment_id})
            operator = await client.get("/forward/operator-status", params={"experiment_id": experiment.experiment_id})
            assert status.status_code == report.status_code == trades.status_code == operator.status_code == 200
            assert status.json()["experiment"]["state"] == "COLLECTING"
            assert report.json()["completed_trades"] == 0
            assert trades.json() == []
            assert operator.json()["state"] == "COLLECTING"
            assert operator.json()["completed_trades"] == 0
            assert (await client.post("/forward/report")).status_code == 405
