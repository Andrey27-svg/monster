from datetime import UTC, datetime, timedelta

import pytest

from monster.integrity.models import ForwardTrialEventType, IntegrityStatus
from monster.integrity.repository import InMemoryForwardIntegrityRepository
from monster.integrity.service import ForwardIntegrityError, ForwardIntegrityService


NOW = datetime(2026, 8, 21, 12, tzinfo=UTC)


async def append_completed(service, number, *, experiment="exp"):
    return await service.append(
        experiment_id=experiment, event_type=ForwardTrialEventType.TRADE_COMPLETED,
        event_time=NOW + timedelta(minutes=number), source="TEST",
        enrollment_id=f"enrollment-{number}", trade_id=f"trade-{number}",
        recorded_at=NOW + timedelta(minutes=number),
    )


@pytest.mark.asyncio
async def test_uninitialized_ledger_fails_closed():
    service = ForwardIntegrityService(InMemoryForwardIntegrityRepository())
    value = await service.snapshot("exp")
    assert value.status is IntegrityStatus.UNINITIALIZED and value.research_fail_closed


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [1, 2, 3, 5, 8])
async def test_authoritative_n_is_distinct_completed_identity(count):
    service = ForwardIntegrityService(InMemoryForwardIntegrityRepository())
    for value in range(count):
        await append_completed(service, value)
    result = await service.snapshot("exp")
    assert result.authoritative_n == count
    assert "distinct(enrollment_id,trade_id)" in result.computed_from


@pytest.mark.asyncio
async def test_completed_n_monotonic():
    service = ForwardIntegrityService(InMemoryForwardIntegrityRepository())
    await append_completed(service, 1)
    first = await service.snapshot("exp")
    await append_completed(service, 2)
    second = await service.snapshot("exp")
    assert second.authoritative_n > first.authoritative_n


@pytest.mark.asyncio
async def test_duplicate_completed_event_is_idempotent():
    service = ForwardIntegrityService(InMemoryForwardIntegrityRepository())
    first = await append_completed(service, 1)
    second = await service.append(
        experiment_id="exp", event_type=ForwardTrialEventType.TRADE_COMPLETED,
        event_time=first.event_time, source="TEST", enrollment_id="enrollment-1",
        trade_id="trade-1", recorded_at=first.recorded_at,
    )
    assert second.event_id == first.event_id
    assert (await service.snapshot("exp")).authoritative_n == 1


@pytest.mark.asyncio
async def test_second_completed_fact_same_identity_does_not_double_count():
    service = ForwardIntegrityService(InMemoryForwardIntegrityRepository())
    await append_completed(service, 1)
    await service.append(
        experiment_id="exp", event_type=ForwardTrialEventType.TRADE_COMPLETED,
        event_time=NOW + timedelta(hours=1), source="CORRECTION_IMPORT",
        enrollment_id="enrollment-1", trade_id="trade-1", recorded_at=NOW + timedelta(hours=1),
    )
    value = await service.snapshot("exp")
    assert value.authoritative_n == 1 and value.duplicate_completed_events == 1


@pytest.mark.asyncio
async def test_invalidation_is_append_only_and_does_not_decrement_n():
    repo = InMemoryForwardIntegrityRepository()
    service = ForwardIntegrityService(repo)
    await append_completed(service, 1)
    await service.append(
        experiment_id="exp", event_type=ForwardTrialEventType.INVALIDATED,
        event_time=NOW + timedelta(hours=2), source="OPERATOR",
        enrollment_id="enrollment-1", trade_id="trade-1", reason="documented invalidation",
    )
    value = await service.snapshot("exp")
    assert value.authoritative_n == 1 and value.invalidated_events == 1
    assert len(await repo.list_events("exp")) == 2


@pytest.mark.asyncio
async def test_completed_trade_disappearance_detected_as_regression():
    repo = InMemoryForwardIntegrityRepository()
    service = ForwardIntegrityService(repo)
    event = await append_completed(service, 1)
    await service.snapshot("exp")
    repo.events.pop(event.event_id)  # simulate storage corruption impossible through public API
    value = await service.snapshot("exp", record_checkpoint=False)
    assert value.status is IntegrityStatus.INTEGRITY_ERROR_N_REGRESSION
    assert value.research_fail_closed and value.delta == -1


@pytest.mark.asyncio
async def test_stale_cached_n_rejected_low():
    service = ForwardIntegrityService(InMemoryForwardIntegrityRepository())
    await append_completed(service, 1)
    with pytest.raises(ForwardIntegrityError, match="STALE_CACHED_N_REJECTED"):
        await service.validate_cached_n("exp", 0)


@pytest.mark.asyncio
async def test_stale_cached_n_rejected_high():
    service = ForwardIntegrityService(InMemoryForwardIntegrityRepository())
    await append_completed(service, 1)
    with pytest.raises(ForwardIntegrityError, match="cached=2"):
        await service.validate_cached_n("exp", 2)


@pytest.mark.asyncio
async def test_valid_cached_n_accepted():
    service = ForwardIntegrityService(InMemoryForwardIntegrityRepository())
    await append_completed(service, 1)
    assert await service.validate_cached_n("exp", 1) == 1


@pytest.mark.asyncio
async def test_non_completed_events_never_increment_n():
    service = ForwardIntegrityService(InMemoryForwardIntegrityRepository())
    for index, event_type in enumerate(ForwardTrialEventType):
        if event_type is ForwardTrialEventType.TRADE_COMPLETED:
            continue
        await service.append(
            experiment_id="exp", event_type=event_type, event_time=NOW + timedelta(seconds=index),
            source="TEST", enrollment_id="enrollment", trade_id="trade",
            recorded_at=NOW + timedelta(seconds=index),
        )
    assert (await service.snapshot("exp")).authoritative_n == 0


@pytest.mark.asyncio
async def test_ledger_fingerprint_changes_on_append():
    service = ForwardIntegrityService(InMemoryForwardIntegrityRepository())
    await append_completed(service, 1)
    first = await service.snapshot("exp")
    await append_completed(service, 2)
    second = await service.snapshot("exp")
    assert first.ledger_fingerprint != second.ledger_fingerprint


@pytest.mark.asyncio
async def test_event_payload_is_immutable():
    service = ForwardIntegrityService(InMemoryForwardIntegrityRepository())
    event = await append_completed(service, 1)
    with pytest.raises(Exception):
        event.reason = "rewrite"
