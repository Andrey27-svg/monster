from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from monster.forward.models import ExperimentState
from monster.forward.service import ForwardValidationService
from monster.market.models import Symbol
from monster.storage.database import Base
from monster.storage.forward import SQLAlchemyForwardRepository
from tests.forward.test_service import T0, candidate, components, result, snapshot


async def main() -> None:
    with tempfile.TemporaryDirectory(prefix="monster-forward-benchmark-") as folder:
        path = Path(folder) / "forward.sqlite"
        engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        baseline = path.stat().st_size
        repository = SQLAlchemyForwardRepository(async_sessionmaker(engine, expire_on_commit=False))
        service = ForwardValidationService(repository)
        started = time.perf_counter()
        experiment = await service.create_experiment(
            name="storage-benchmark", account_id="default", universe=tuple(Symbol),
            venues=("BINANCE_SPOT",), component_fingerprints=components(),
            baseline_version="baseline-v1", risk_version="risk-v1", code_version="benchmark",
            schema_version="0019", created_at=T0,
        )
        await service.transition(experiment.experiment_id, ExperimentState.SEALED, at=T0, current_config_fingerprint="0" * 64)
        experiment = await service.transition(experiment.experiment_id, ExperimentState.COLLECTING, at=T0, current_config_fingerprint="0" * 64)
        for index in range(1, 101):
            entry = T0 + timedelta(minutes=index)
            enrollment = await service.enroll_candidate(
                experiment.experiment_id,
                candidate(index, entry=entry),
                snapshot(as_of=entry).model_copy(update={"snapshot_id": f"snapshot-{index}"}),
                current_config_fingerprint="0" * 64,
            )
            await service.save_result(enrollment, result(enrollment, index=index))
            await service.record_autopsy(
                enrollment, at=entry + timedelta(minutes=6), attempt=1,
                autopsy_id=f"autopsy-{index}", experience_id=f"experience-{index}",
            )
        await service.update_milestones(experiment.experiment_id, at=T0 + timedelta(days=1))
        runtime = time.perf_counter() - started
        await engine.dispose()
        final = path.stat().st_size
        growth = final - baseline
        payload = {
            "synthetic_integration_only": True,
            "trades": 100,
            "baseline_bytes": baseline,
            "final_bytes": final,
            "growth_bytes": growth,
            "growth_bytes_per_completed_autopsied_trade": growth / 100,
            "runtime_seconds": runtime,
            "runtime_seconds_per_trade": runtime / 100,
        }
        output = Path("artifacts/phase8_6_forward_storage_benchmark.json")
        output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(json.dumps(payload, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
