from __future__ import annotations

from datetime import timedelta

from monster.intelligence.models import HistoricalMode
from monster.runtime.models import IngestionMode
from tests.intelligence.helpers import NOW, batch, item, service, source


async def test_published_before_observed_is_not_known_early() -> None:
    intelligence, _ = await service(source())
    observed = NOW + timedelta(minutes=1)
    await intelligence.ingest_batch(
        batch("official", item("a", "Solana protocol upgrade announced", published_at=NOW), observed_at=observed),
        ingestion_mode=IngestionMode.LIVE_OBSERVED,
        ingested_at=observed,
    )
    before = await intelligence.snapshot(as_of=NOW, mode=HistoricalMode.MONSTER_KNOWN_AT_TIME)
    after = await intelligence.snapshot(as_of=observed, mode=HistoricalMode.MONSTER_KNOWN_AT_TIME)
    assert before.documents == ()
    assert len(after.documents) == 1


async def test_backfilled_document_is_public_history_but_not_live_knowledge() -> None:
    intelligence, _ = await service(source())
    published = NOW - timedelta(hours=7)
    await intelligence.ingest_batch(
        batch("official", item("a", "Ethereum network outage reported", published_at=published), observed_at=NOW),
        ingestion_mode=IngestionMode.BACKFILLED,
        ingested_at=NOW,
    )
    cutoff = published + timedelta(minutes=5)
    known = await intelligence.snapshot(as_of=cutoff, mode=HistoricalMode.MONSTER_KNOWN_AT_TIME)
    research = await intelligence.snapshot(as_of=cutoff, mode=HistoricalMode.HISTORICAL_RESEARCH)
    assert known.documents == ()
    assert len(research.documents) == 1
    assert research.documents[0].ingestion_mode is IngestionMode.BACKFILLED


async def test_future_update_does_not_replace_old_version() -> None:
    intelligence, _ = await service(source())
    await intelligence.ingest_batch(batch("official", item("a", "Solana protocol upgrade announced")), ingestion_mode=IngestionMode.LIVE_OBSERVED)
    updated_at = NOW + timedelta(hours=1)
    await intelligence.ingest_batch(
        batch("official", item("a", "Correction: Solana protocol upgrade postponed"), observed_at=updated_at),
        ingestion_mode=IngestionMode.LIVE_OBSERVED,
        ingested_at=updated_at,
    )
    historical = await intelligence.snapshot(as_of=NOW + timedelta(minutes=30), mode=HistoricalMode.MONSTER_KNOWN_AT_TIME)
    assert len(historical.documents) == 1
    assert "postponed" not in historical.documents[0].normalized_text


async def test_snapshot_fingerprint_is_deterministic() -> None:
    intelligence, _ = await service(source())
    await intelligence.ingest_batch(batch("official", item("a", "Bitcoin protocol upgrade announced")), ingestion_mode=IngestionMode.LIVE_OBSERVED)
    first = await intelligence.snapshot(as_of=NOW, mode=HistoricalMode.MONSTER_KNOWN_AT_TIME)
    second = await intelligence.snapshot(as_of=NOW, mode=HistoricalMode.MONSTER_KNOWN_AT_TIME)
    assert first == second
