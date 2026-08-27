from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from monster.common.fingerprint import fingerprint
from monster.universe.models import (
    Asset, AssetSymbolHistory, EligibilityState, EvidenceQuality,
    InstrumentLifecycleEvent, KnowledgeMode, LifecycleStatus, MarketType,
    ProvenanceMode, SymbolChangeKind, UniverseSelection, Venue, VenueInstrument,
)
from monster.universe.policy import UNIVERSE_POLICY_FINGERPRINT, UNIVERSE_POLICY_VERSION
from monster.universe.repository import InMemoryUniverseRepository
from monster.universe.service import UniverseService, stable_id


T0 = datetime(2024, 1, 1, tzinfo=UTC)


async def instrument(repo, *, key="asset-a", venue=Venue.BINANCE,
                     symbol="AAA", quote="USDT", market=MarketType.SPOT,
                     asset_id=None):
    aid = asset_id or stable_id("fixture-asset", key)
    iid = stable_id("fixture-instrument", key, venue, symbol, quote, market)
    await repo.save_asset(Asset(
        asset_id=aid, identity_key=key, canonical_symbol=symbol,
        source_asset_id=key, identity_quality=EvidenceQuality.COMPLETE,
        first_known_at=T0, created_at=T0,
    ))
    await repo.save_instrument(VenueInstrument(
        instrument_id=iid, asset_id=aid, venue=venue, market_type=market,
        venue_symbol=symbol + quote, base_asset=symbol, quote_asset=quote,
        source_instrument_id=f"{venue}:{symbol}{quote}",
        first_known_at=T0, created_at=T0,
    ))
    await symbol_event(repo, aid, symbol, T0)
    return aid, iid


async def symbol_event(repo, asset_id, symbol, effective, *, observed=None,
                       until=None, kind=SymbolChangeKind.INITIAL):
    values = dict(
        asset_id=asset_id, symbol=symbol, effective_from=effective,
        effective_until=until, observed_at=observed or effective,
        recorded_at=observed or effective, change_kind=kind, source="fixture",
        provenance_mode=ProvenanceMode.DETERMINISTIC_FIXTURE,
        quality=EvidenceQuality.COMPLETE,
    )
    fp = fingerprint(values)
    return await repo.append_symbol(AssetSymbolHistory(
        symbol_event_id=stable_id("fixture-symbol", fp), fingerprint=fp, **values,
    ))


async def lifecycle(repo, iid, status, effective, *, observed=None,
                    quality=EvidenceQuality.COMPLETE, evidence=True,
                    source_event_id=None):
    observed = observed or effective
    values = dict(
        instrument_id=iid, status=status, effective_at=effective,
        observed_at=observed, recorded_at=observed,
        data_available_from=effective if evidence else None,
        data_available_until=None,
        price_history_available=True if evidence else None,
        volume_history_available=True if evidence else None,
        candle_history_available=True if evidence else None,
        critical_gaps=False if evidence else None,
        minimum_history_satisfied=True if evidence else None,
        liquidity_evidence_available=True if evidence else None,
        source="fixture", source_event_id=source_event_id or f"{iid}:{status}:{effective.isoformat()}",
        provenance_mode=ProvenanceMode.DETERMINISTIC_FIXTURE,
        quality=quality, detail={},
    )
    fp = fingerprint(values)
    event = InstrumentLifecycleEvent(
        event_id=stable_id("fixture-event", fp), fingerprint=fp, **values,
    )
    return event, await repo.append_lifecycle(event)


async def snapshot(repo, when, **kwargs):
    return await UniverseService(repo).get_universe(
        as_of=when, venues=kwargs.pop("venues", (Venue.BINANCE,)),
        knowledge_mode=kwargs.pop("knowledge_mode", KnowledgeMode.VALIDATED_HISTORICAL),
        generated_at=T0 + timedelta(days=1000), **kwargs,
    )


async def test_instrument_before_listing_is_excluded():
    repo = InMemoryUniverseRepository(); _, iid = await instrument(repo)
    await lifecycle(repo, iid, LifecycleStatus.TRADING, T0 + timedelta(days=1))
    assert not (await snapshot(repo, T0)).items


async def test_listing_boundary_is_inclusive():
    repo = InMemoryUniverseRepository(); _, iid = await instrument(repo)
    await lifecycle(repo, iid, LifecycleStatus.TRADING, T0)
    assert len((await snapshot(repo, T0)).items) == 1


async def test_instrument_during_trading_is_included():
    repo = InMemoryUniverseRepository(); _, iid = await instrument(repo)
    await lifecycle(repo, iid, LifecycleStatus.TRADING, T0)
    assert (await snapshot(repo, T0 + timedelta(days=3))).items[0].status_at_time is LifecycleStatus.TRADING


async def test_instrument_after_delisting_is_excluded_at_exact_boundary():
    repo = InMemoryUniverseRepository(); _, iid = await instrument(repo)
    await lifecycle(repo, iid, LifecycleStatus.TRADING, T0)
    end = T0 + timedelta(days=2)
    await lifecycle(repo, iid, LifecycleStatus.DELISTED, end)
    assert len((await snapshot(repo, end - timedelta(microseconds=1))).items) == 1
    assert not (await snapshot(repo, end)).items


@pytest.mark.parametrize("status,expected", [
    (LifecycleStatus.SUSPENDED, EligibilityState.INELIGIBLE),
    (LifecycleStatus.UNKNOWN, EligibilityState.UNKNOWN),
])
async def test_non_trading_lifecycle_is_explicit(status, expected):
    repo = InMemoryUniverseRepository(); _, iid = await instrument(repo)
    await lifecycle(repo, iid, status, T0)
    item = (await snapshot(repo, T0)).items[0]
    assert item.status_at_time is status and item.eligibility is expected


async def test_ticker_rename_uses_stable_asset_identity():
    repo = InMemoryUniverseRepository(); aid, iid = await instrument(repo, symbol="ABC")
    await lifecycle(repo, iid, LifecycleStatus.TRADING, T0)
    await symbol_event(repo, aid, "XYZ", T0 + timedelta(days=1), kind=SymbolChangeKind.RENAME)
    before = await snapshot(repo, T0)
    after = await snapshot(repo, T0 + timedelta(days=1))
    assert before.items[0].asset_id == after.items[0].asset_id
    assert (before.items[0].symbol_at_time, after.items[0].symbol_at_time) == ("ABC", "XYZ")


async def test_same_ticker_reused_by_different_asset_is_not_merged():
    repo = InMemoryUniverseRepository()
    one, i1 = await instrument(repo, key="old", symbol="ABC")
    two, i2 = await instrument(repo, key="new", symbol="ABC", venue=Venue.BYBIT)
    await lifecycle(repo, i1, LifecycleStatus.TRADING, T0)
    await lifecycle(repo, i2, LifecycleStatus.TRADING, T0)
    value = await snapshot(repo, T0, venues=(Venue.BINANCE, Venue.BYBIT))
    assert {x.asset_id for x in value.items} == {one, two}


async def test_venue_specific_listing_and_unavailable_other_venue():
    repo = InMemoryUniverseRepository(); _, iid = await instrument(repo)
    await lifecycle(repo, iid, LifecycleStatus.TRADING, T0)
    assert len((await snapshot(repo, T0, venues=(Venue.BINANCE,))).items) == 1
    assert not (await snapshot(repo, T0, venues=(Venue.BYBIT,))).items


async def test_quote_asset_filtering():
    repo = InMemoryUniverseRepository()
    _, usdt = await instrument(repo, key="usdt", quote="USDT")
    _, usdc = await instrument(repo, key="usdc", quote="USDC")
    await lifecycle(repo, usdt, LifecycleStatus.TRADING, T0)
    await lifecycle(repo, usdc, LifecycleStatus.TRADING, T0)
    value = await snapshot(repo, T0, quote_asset="usdc")
    assert [x.quote_asset for x in value.items] == ["USDC"]


async def test_spot_filter_and_future_market_extension_is_ineligible():
    repo = InMemoryUniverseRepository()
    _, spot = await instrument(repo, key="spot")
    _, future = await instrument(repo, key="future", market=MarketType.FUTURE)
    await lifecycle(repo, spot, LifecycleStatus.TRADING, T0)
    event, _ = await lifecycle(repo, future, LifecycleStatus.TRADING, T0)
    assert len((await snapshot(repo, T0)).items) == 1
    assert UniverseService.eligibility(event, MarketType.FUTURE)[0] is EligibilityState.INELIGIBLE


async def test_partial_metadata_is_not_falsely_eligible_or_complete():
    repo = InMemoryUniverseRepository(); _, iid = await instrument(repo)
    await lifecycle(repo, iid, LifecycleStatus.TRADING, T0, evidence=False,
                    quality=EvidenceQuality.PARTIAL)
    value = await snapshot(repo, T0)
    assert value.items[0].eligibility is EligibilityState.INSUFFICIENT_DATA
    assert value.coverage.value == "PARTIAL"


async def test_survivorship_audit_keeps_later_dead_asset_at_historical_t():
    repo = InMemoryUniverseRepository(); _, dead = await instrument(repo, key="dead")
    _, alive = await instrument(repo, key="alive", symbol="BBB")
    await lifecycle(repo, dead, LifecycleStatus.TRADING, T0)
    await lifecycle(repo, alive, LifecycleStatus.TRADING, T0)
    await lifecycle(repo, dead, LifecycleStatus.DELISTED, T0 + timedelta(days=5))
    service = UniverseService(repo)
    audit = await service.survivorship_audit(
        historical_as_of=T0, current_as_of=T0 + timedelta(days=10),
        venues=(Venue.BINANCE,),
    )
    assert audit.assets_known_at_historical_t == 2
    assert audit.assets_still_active_today == 1
    assert audit.assets_later_delisted_or_inactive == 1
    assert audit.historical_universe_lost_percentage == 50


async def test_provenance_and_three_times_are_retained():
    repo = InMemoryUniverseRepository(); _, iid = await instrument(repo)
    event, _ = await lifecycle(repo, iid, LifecycleStatus.TRADING, T0)
    item = (await snapshot(repo, T0)).items[0]
    assert item.provenance_mode is ProvenanceMode.DETERMINISTIC_FIXTURE
    assert item.effective_at == event.effective_at == item.observed_at == item.recorded_at


async def test_naive_timestamp_is_rejected_and_offset_is_normalized():
    with pytest.raises(ValueError):
        Asset(asset_id="a", identity_key="a", canonical_symbol="A", source_asset_id="a",
              identity_quality=EvidenceQuality.COMPLETE, first_known_at=datetime(2024, 1, 1), created_at=T0)
    value = Asset(asset_id="a", identity_key="a", canonical_symbol="A", source_asset_id="a",
                  identity_quality=EvidenceQuality.COMPLETE,
                  first_known_at=datetime.fromisoformat("2024-01-01T03:00:00+03:00"), created_at=T0)
    assert value.first_known_at == T0


async def test_subsecond_listing_boundary_and_no_future_lifecycle_leakage():
    repo = InMemoryUniverseRepository(); _, iid = await instrument(repo)
    boundary = T0 + timedelta(microseconds=123456)
    await lifecycle(repo, iid, LifecycleStatus.TRADING, boundary, observed=boundary + timedelta(days=1))
    assert not (await snapshot(repo, boundary - timedelta(microseconds=1))).items
    assert len((await snapshot(repo, boundary, knowledge_mode=KnowledgeMode.VALIDATED_HISTORICAL)).items) == 1
    assert not (await snapshot(repo, boundary, knowledge_mode=KnowledgeMode.KNOWN_AT_TIME)).items


async def test_duplicate_lifecycle_event_is_idempotent():
    repo = InMemoryUniverseRepository(); _, iid = await instrument(repo)
    event, inserted = await lifecycle(repo, iid, LifecycleStatus.TRADING, T0)
    assert inserted is True
    assert await repo.append_lifecycle(event) is False


async def test_conflicting_source_evidence_is_explicit():
    repo = InMemoryUniverseRepository(); _, iid = await instrument(repo)
    await lifecycle(repo, iid, LifecycleStatus.TRADING, T0, source_event_id="one")
    await lifecycle(repo, iid, LifecycleStatus.SUSPENDED, T0, source_event_id="two")
    item = (await snapshot(repo, T0)).items[0]
    assert item.quality is EvidenceQuality.CONFLICT
    assert item.status_at_time is LifecycleStatus.UNKNOWN
    assert item.eligibility is EligibilityState.UNKNOWN


async def test_primary_union_and_intersection_use_stable_identity_not_ticker():
    repo = InMemoryUniverseRepository(); shared = stable_id("shared", "bitcoin")
    for venue in (Venue.BINANCE, Venue.BYBIT):
        _, iid = await instrument(repo, key="bitcoin", venue=venue, symbol="BTC", asset_id=shared)
        await lifecycle(repo, iid, LifecycleStatus.TRADING, T0)
    union = await snapshot(repo, T0, venues=(Venue.BINANCE, Venue.BYBIT), selection=UniverseSelection.UNION)
    intersection = await snapshot(repo, T0, venues=(Venue.BINANCE, Venue.BYBIT), selection=UniverseSelection.INTERSECTION)
    primary = await snapshot(repo, T0, venues=(Venue.BYBIT, Venue.BINANCE), selection=UniverseSelection.PRIMARY)
    assert len(union.items) == len(intersection.items) == 2
    assert {x.venue for x in primary.items} == {Venue.BYBIT}


def test_policy_is_versioned_and_reproducibly_fingerprinted():
    assert UNIVERSE_POLICY_VERSION == "point-in-time-universe-v1"
    assert len(UNIVERSE_POLICY_FINGERPRINT) == 64
