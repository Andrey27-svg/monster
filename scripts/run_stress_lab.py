from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

from monster.common.config import get_settings
from monster.experiment.models import ResourcePolicy
from monster.experiment.resource import ResourceGovernor
from monster.storage.database import create_database_engine, create_session_factory
from monster.storage.stress import SQLAlchemyStressAuditRepository
from monster.stress.catalog import phase_7_5_scenarios
from monster.stress.executor import DefaultStressExecutor
from monster.stress.repository import InMemoryStressAuditRepository
from monster.stress.runner import StressRunner


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description="Run bounded deterministic Phase 7.5 attacks")
    value.add_argument("--output", type=Path)
    value.add_argument("--persist", action="store_true")
    return value


async def main() -> None:
    args = parser().parse_args()
    policy = ResourcePolicy(max_workers=1, gpu_enabled=False)
    governor = ResourceGovernor(policy)
    governor.ensure_estimated_output(2 * 1024 * 1024)
    settings = get_settings()
    engine = None
    if args.persist:
        engine = create_database_engine(settings.database_url)
        audit = SQLAlchemyStressAuditRepository(create_session_factory(engine))
    else:
        audit = InMemoryStressAuditRepository(max_entries=256)
    started = time.perf_counter()
    report = await StressRunner(DefaultStressExecutor(), audit=audit).run(
        phase_7_5_scenarios()
    )
    resource = governor.ensure_within_limits()
    payload = {
        "phase": "7.5",
        "mode": "SYNTHETIC_ADVERSARIAL_LOCAL_ONLY",
        "new_30d_trading_replay": False,
        "runtime_seconds": time.perf_counter() - started,
        "report": report.model_dump(mode="json"),
        "resource": resource.model_dump(mode="json"),
        "audit_rows": len(await audit.history(limit=1000)),
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    if engine is not None:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
