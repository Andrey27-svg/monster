from __future__ import annotations

from decimal import Decimal

import pytest

from monster.forward.models import EnrollmentStatus
from monster.operator import forward_operator_snapshot
from tests.forward.test_service import (
    T0,
    candidate,
    collecting_service,
    result,
    snapshot,
)


@pytest.mark.asyncio
async def test_forward_snapshot_zero_is_read_only():
    _, repository, experiment = await collecting_service()
    before_experiments = dict(repository.experiments)
    before_audit = dict(repository.audit)

    value = await forward_operator_snapshot(repository)

    assert value["experiment_id"] == experiment.experiment_id
    assert value["state"] == "COLLECTING"
    assert value["completed_trades"] == 0
    assert value["sample_warning"] == "No completed forward trades yet."
    assert value["next_milestone"] == 10
    assert repository.experiments == before_experiments
    assert repository.audit == before_audit


@pytest.mark.asyncio
async def test_forward_snapshot_counts_open_completed_and_autopsy():
    service, repository, experiment = await collecting_service()
    first = await service.enroll_candidate(
        experiment.experiment_id,
        candidate(1),
        snapshot(),
        current_config_fingerprint="0" * 64,
    )
    await service.save_result(first, result(first, pnl=Decimal("2")))
    await service.record_autopsy(
        first,
        at=T0.replace(hour=11),
        attempt=1,
        autopsy_id="autopsy-1",
        experience_id="experience-1",
    )
    await service.enroll_candidate(
        experiment.experiment_id,
        candidate(2),
        snapshot().model_copy(update={"snapshot_id": "snapshot-2"}),
        current_config_fingerprint="0" * 64,
    )

    value = await forward_operator_snapshot(repository)

    assert value["completed_trades"] == 1
    assert value["open_trades"] == 1
    assert value["eligible"] == value["enrolled"] == 2
    assert value["autopsied"] == 1
    assert value["pending_autopsy"] == value["failed_autopsy"] == 0
