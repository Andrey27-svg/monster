from __future__ import annotations

from datetime import timedelta

import pytest

from monster.intelligence.collector import CollectionBatch
from monster.intelligence.models import (
    AffectedScope,
    BackfillStatus,
    SourceHealthState,
    SourceType,
)
from monster.intelligence.service import CollectorCoordinator
from monster.runtime.models import IngestionMode
from tests.intelligence.helpers import NOW, batch, item, service, source


class FakeCollector:
    def __init__(self, source_value, batch_value: CollectionBatch | None = None, error: Exception | None = None) -> None:
        self.source = source_value
        self.batch_value = batch_value
        self.error = error
        self.cursor_seen = None
        self.closed = False

    async def backfill(self, *, observed_at, cursor=None):
        self.cursor_seen = cursor
        if self.error:
            raise self.error
        assert self.batch_value is not None
        return self.batch_value.model_copy(update={"observed_at": observed_at})

    async def poll_latest(self, *, observed_at):
        if self.error:
            raise self.error
        assert self.batch_value is not None
        return self.batch_value.model_copy(update={"observed_at": observed_at})

    async def close(self):
        self.closed = True


def test_all_required_source_types_are_representable() -> None:
    assert {item.value for item in SourceType} == {
        "OFFICIAL", "MEDIA", "SOCIAL", "FORUM_COMMUNITY", "MESSAGING", "BLOG_ANALYST", "AGGREGATOR"
    }


def test_all_affected_scopes_are_representable() -> None:
    assert {item.value for item in AffectedScope} == {
        "ASSET", "ECOSYSTEM", "EXCHANGE", "MARKET_WIDE", "MACRO", "UNKNOWN"
    }


async def test_startup_backfill_marks_bounded_history_partial() -> None:
    definition = source()
    intelligence, repository = await service(definition)
    collector = FakeCollector(definition, batch("official", item("a", "Bitcoin protocol upgrade announced")))
    coordinator = CollectorCoordinator(intelligence, (collector,), now=lambda: NOW)
    result = await coordinator.startup_backfill()
    cursor = await repository.get_cursor("official")
    assert result == {"official": "PARTIAL"}
    assert cursor is not None and cursor.backfill_status is BackfillStatus.PARTIAL
    assert (await repository.list_documents())[0].ingestion_mode is IngestionMode.BACKFILLED


async def test_cursor_is_resumed_without_duplicate_document() -> None:
    definition = source()
    intelligence, repository = await service(definition)
    collector = FakeCollector(definition, batch("official", item("a", "Bitcoin protocol upgrade announced")))
    first = CollectorCoordinator(intelligence, (collector,), now=lambda: NOW)
    await first.startup_backfill()
    second_collector = FakeCollector(definition, batch("official", item("a", "Bitcoin protocol upgrade announced")))
    second = CollectorCoordinator(intelligence, (second_collector,), now=lambda: NOW + timedelta(hours=1))
    await second.startup_backfill()
    assert second_collector.cursor_seen is not None
    assert len(await repository.list_documents()) == 1
    assert len(await repository.list_observations()) == 1


async def test_one_source_failure_does_not_stop_other_source() -> None:
    good = source("good")
    bad = source("bad")
    intelligence, repository = await service(good, bad)
    coordinator = CollectorCoordinator(intelligence, (
        FakeCollector(bad, error=http_error("500")),
        FakeCollector(good, batch("good", item("a", "Solana protocol upgrade announced", source_id="good"))),
    ), now=lambda: NOW)
    result = await coordinator.startup_backfill()
    health = {item.source_id: item.state for item in await repository.list_health()}
    assert result == {"bad": "FAILED", "good": "PARTIAL"}
    assert health["bad"] is SourceHealthState.DEGRADED
    assert health["good"] is SourceHealthState.HEALTHY
    assert len(await repository.list_documents()) == 1


def http_error(message: str) -> Exception:
    return RuntimeError(message)


@pytest.mark.parametrize(
    ("message", "expected"),
    [("429 rate limited", SourceHealthState.RATE_LIMITED), ("timeout", SourceHealthState.DEGRADED), ("malformed RSS", SourceHealthState.DEGRADED)],
)
async def test_source_failures_have_independent_health(message: str, expected: SourceHealthState) -> None:
    definition = source()
    intelligence, repository = await service(definition)
    coordinator = CollectorCoordinator(intelligence, (FakeCollector(definition, error=RuntimeError(message)),), now=lambda: NOW)
    await coordinator.startup_backfill()
    health = (await repository.list_health())[0]
    assert health.state is expected


async def test_live_poll_after_backfill_preserves_first_seen_and_changes_provenance_only_for_new_item() -> None:
    definition = source()
    intelligence, repository = await service(definition)
    first_item = item("a", "Bitcoin protocol upgrade announced")
    collector = FakeCollector(definition, batch("official", first_item))
    coordinator = CollectorCoordinator(intelligence, (collector,), now=lambda: NOW)
    await coordinator.startup_backfill()
    await coordinator.poll_once()
    document = (await repository.list_documents())[0]
    cursor = await repository.get_cursor("official")
    assert document.first_seen_at == NOW
    assert document.ingestion_mode is IngestionMode.BACKFILLED
    assert cursor is not None and cursor.last_live_observation == NOW
    assert len(await repository.list_observations()) == 2


async def test_two_similar_events_on_different_dates_remain_separate() -> None:
    intelligence, repository = await service(source())
    await intelligence.ingest_batch(batch(
        "official",
        item("a", "Solana exploit reported on 2026-08-12 10:00 UTC"),
        item("b", "Solana exploit reported on 2026-08-13 10:00 UTC"),
    ), ingestion_mode=IngestionMode.LIVE_OBSERVED)
    latest = {}
    for event in await repository.list_events():
        latest[event.event_family_id] = event
    assert len(latest) == 2
