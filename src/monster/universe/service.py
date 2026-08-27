from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, uuid5

from monster.common.fingerprint import fingerprint
from monster.universe.models import (
    Asset, AssetSymbolHistory, EligibilityState, EvidenceQuality,
    HistoricalCoverage, InstrumentLifecycleEvent, KnowledgeMode,
    LifecycleStatus, MarketType, ProviderSnapshot, ProvenanceMode,
    SurvivorshipAudit, SymbolChangeKind, UniverseItem, UniverseSelection,
    UniverseSnapshot, Venue, VenueInstrument,
)
from monster.universe.policy import UNIVERSE_POLICY_FINGERPRINT, UNIVERSE_POLICY_VERSION
from monster.universe.repository import UniverseRepository


def stable_id(kind: str, *parts: object) -> str:
    value = "monster:universe:" + kind + ":" + ":".join(map(str, parts))
    return str(uuid5(NAMESPACE_URL, value))


def visible_event(event: InstrumentLifecycleEvent, as_of: datetime,
                  mode: KnowledgeMode) -> bool:
    if event.effective_at > as_of:
        return False
    if mode is KnowledgeMode.KNOWN_AT_TIME:
        return event.observed_at <= as_of and event.recorded_at <= as_of
    return event.provenance_mode in {
        ProvenanceMode.VALIDATED_EXCHANGE_HISTORY,
        ProvenanceMode.DETERMINISTIC_FIXTURE,
    }


class UniverseService:
    def __init__(self, repository: UniverseRepository) -> None:
        self.repository = repository

    async def ingest_provider_snapshot(
        self, snapshot: ProviderSnapshot, *, recorded_at: datetime | None = None
    ) -> int:
        recorded = (recorded_at or snapshot.observed_at).astimezone(UTC)
        appended = 0
        for source in snapshot.instruments:
            asset_id = stable_id("asset", source.source_asset_id)
            instrument_id = stable_id("instrument", source.source_instrument_id)
            await self.repository.save_asset(Asset(
                asset_id=asset_id, identity_key=source.source_asset_id,
                canonical_symbol=source.base_asset,
                source_asset_id=source.source_asset_id,
                identity_quality=source.quality,
                first_known_at=source.observed_at, created_at=recorded,
            ))
            await self.repository.save_instrument(VenueInstrument(
                instrument_id=instrument_id, asset_id=asset_id,
                venue=source.venue, market_type=source.market_type,
                venue_symbol=source.venue_symbol, base_asset=source.base_asset,
                quote_asset=source.quote_asset,
                source_instrument_id=source.source_instrument_id,
                first_known_at=source.observed_at, created_at=recorded,
            ))
            event_values = dict(
                instrument_id=instrument_id, status=source.status,
                effective_at=source.effective_at, observed_at=source.observed_at,
                recorded_at=recorded,
                data_available_from=source.data_available_from,
                data_available_until=source.data_available_until,
                price_history_available=None, volume_history_available=None,
                candle_history_available=None, critical_gaps=None,
                minimum_history_satisfied=None,
                liquidity_evidence_available=None, source=source.source,
                source_event_id=f"{source.source_instrument_id}:{source.observed_at.isoformat()}:{source.status.value}",
                provenance_mode=source.provenance_mode, quality=source.quality,
                detail=source.detail,
            )
            event_fingerprint = fingerprint(event_values)
            event = InstrumentLifecycleEvent(
                event_id=stable_id("lifecycle", event_fingerprint),
                fingerprint=event_fingerprint, **event_values,
            )
            symbol_values = dict(
                asset_id=asset_id, symbol=source.base_asset,
                effective_from=source.effective_at, effective_until=None,
                observed_at=source.observed_at, recorded_at=recorded,
                change_kind=SymbolChangeKind.INITIAL, source=source.source,
                provenance_mode=source.provenance_mode, quality=source.quality,
            )
            symbol_fingerprint = fingerprint(symbol_values)
            await self.repository.append_symbol(AssetSymbolHistory(
                symbol_event_id=stable_id("symbol", symbol_fingerprint),
                fingerprint=symbol_fingerprint, **symbol_values,
            ))
            appended += int(await self.repository.append_lifecycle(event))
        return appended

    @staticmethod
    def eligibility(event: InstrumentLifecycleEvent, market_type: MarketType):
        if market_type is not MarketType.SPOT:
            return EligibilityState.INELIGIBLE, ("MARKET_TYPE_NOT_ENABLED_FOR_RESEARCH",)
        if event.status is LifecycleStatus.UNKNOWN:
            return EligibilityState.UNKNOWN, ("LIFECYCLE_UNKNOWN",)
        if event.status is not LifecycleStatus.TRADING:
            return EligibilityState.INELIGIBLE, (f"STATUS_{event.status.value}",)
        fields = (
            ("PRICE_HISTORY_MISSING", event.price_history_available),
            ("VOLUME_HISTORY_MISSING", event.volume_history_available),
            ("CANDLE_HISTORY_MISSING", event.candle_history_available),
            ("MINIMUM_HISTORY_NOT_PROVEN", event.minimum_history_satisfied),
            ("LIQUIDITY_EVIDENCE_MISSING", event.liquidity_evidence_available),
        )
        if event.critical_gaps is True:
            return EligibilityState.INELIGIBLE, ("CRITICAL_DATA_GAPS",)
        missing = tuple(reason for reason, value in fields if value is not True)
        if event.critical_gaps is None:
            missing += ("GAP_STATE_UNKNOWN",)
        if missing:
            return EligibilityState.INSUFFICIENT_DATA, missing
        return EligibilityState.ELIGIBLE, ()

    async def get_universe(
        self, *, as_of: datetime, venues: tuple[Venue, ...],
        market_type: MarketType = MarketType.SPOT,
        selection: UniverseSelection = UniverseSelection.UNION,
        quote_asset: str | None = None,
        knowledge_mode: KnowledgeMode = KnowledgeMode.KNOWN_AT_TIME,
        generated_at: datetime | None = None,
    ) -> UniverseSnapshot:
        as_of = as_of.astimezone(UTC)
        generated_at = (generated_at or datetime.now(UTC)).astimezone(UTC)
        quote = quote_asset.upper() if quote_asset else None
        instruments = tuple(item for item in await self.repository.list_instruments()
                            if item.venue in venues and item.market_type is market_type
                            and (quote is None or item.quote_asset == quote))
        if selection is UniverseSelection.PRIMARY and venues:
            instruments = tuple(x for x in instruments if x.venue is venues[0])
        assets = {x.asset_id: x for x in await self.repository.list_assets()}
        lifecycle = await self.repository.list_lifecycle(tuple(x.instrument_id for x in instruments))
        symbols = await self.repository.list_symbols(tuple({x.asset_id for x in instruments}))
        events_by_instrument: dict[str, list[InstrumentLifecycleEvent]] = defaultdict(list)
        for event in lifecycle:
            if visible_event(event, as_of, knowledge_mode):
                events_by_instrument[event.instrument_id].append(event)
        symbols_by_asset: dict[str, list[AssetSymbolHistory]] = defaultdict(list)
        for symbol in symbols:
            known = knowledge_mode is KnowledgeMode.VALIDATED_HISTORICAL or (
                symbol.observed_at <= as_of and symbol.recorded_at <= as_of)
            if (symbol.effective_from <= as_of and known
                    and (symbol.effective_until is None or as_of < symbol.effective_until)):
                symbols_by_asset[symbol.asset_id].append(symbol)

        candidates = []
        for instrument in instruments:
            history = events_by_instrument[instrument.instrument_id]
            if not history:
                continue
            latest_time = max(x.effective_at for x in history)
            latest = [x for x in history if x.effective_at == latest_time]
            selected = max(latest, key=lambda x: (x.observed_at, x.recorded_at, x.event_id))
            quality = selected.quality if len({x.status for x in latest}) == 1 else EvidenceQuality.CONFLICT
            candidates.append((instrument, assets[instrument.asset_id], selected, quality))
        if selection is UniverseSelection.INTERSECTION and venues:
            sets = [{a.asset_id for i, a, _, _ in candidates if i.venue is venue}
                    for venue in venues]
            common = set.intersection(*sets) if sets else set()
            candidates = [row for row in candidates if row[1].asset_id in common]

        items: list[UniverseItem] = []
        warnings: set[str] = set()
        for instrument, asset, event, quality in candidates:
            # A point-in-time universe contains available instruments, not a
            # tombstone catalogue.  Lifecycle evidence remains append-only and
            # is used by the survivorship audit after an instrument disappears.
            if quality is not EvidenceQuality.CONFLICT and event.status in {
                LifecycleStatus.ANNOUNCED,
                LifecycleStatus.DELISTED,
                LifecycleStatus.INACTIVE,
            }:
                continue
            symbol_history = symbols_by_asset[asset.asset_id]
            symbol_at_time = (max(symbol_history, key=lambda x: (x.effective_from, x.symbol_event_id)).symbol
                              if symbol_history else asset.canonical_symbol)
            if quality is EvidenceQuality.CONFLICT:
                status = LifecycleStatus.UNKNOWN
                eligibility, reasons = EligibilityState.UNKNOWN, ("CONFLICTING_LIFECYCLE_EVIDENCE",)
                warnings.add("CONFLICTING_LIFECYCLE_EVIDENCE")
            else:
                status = event.status
                eligibility, reasons = self.eligibility(event, instrument.market_type)
            history = events_by_instrument[instrument.instrument_id]
            listing = min((x.effective_at for x in history if x.status in {LifecycleStatus.LISTED, LifecycleStatus.TRADING}), default=None)
            ending = min((x.effective_at for x in history if x.status in {LifecycleStatus.DELISTED, LifecycleStatus.INACTIVE}), default=None)
            items.append(UniverseItem(
                asset_id=asset.asset_id, instrument_id=instrument.instrument_id,
                canonical_symbol=asset.canonical_symbol, symbol_at_time=symbol_at_time,
                base_asset=instrument.base_asset, quote_asset=instrument.quote_asset,
                venue=instrument.venue, market_type=instrument.market_type,
                first_known_at=asset.first_known_at, listing_at=listing,
                trading_start_at=listing, delisting_at=ending, trading_end_at=ending,
                status_at_time=status, data_available_from=event.data_available_from,
                data_available_until=event.data_available_until,
                eligibility=eligibility, eligibility_reasons=reasons,
                source=event.source, provenance_mode=event.provenance_mode,
                effective_at=event.effective_at, observed_at=event.observed_at,
                recorded_at=event.recorded_at, quality=quality,
                evidence_event_ids=tuple(sorted(x.event_id for x in history)),
            ))
            if quality is not EvidenceQuality.COMPLETE:
                warnings.add("PARTIAL_OR_UNKNOWN_EVIDENCE")
            if status is LifecycleStatus.UNKNOWN:
                warnings.add("UNKNOWN_LIFECYCLE")
        items.sort(key=lambda x: (x.asset_id, x.venue.value, x.instrument_id))
        if not items:
            coverage = HistoricalCoverage.UNAVAILABLE
            warnings.add("NO_VISIBLE_UNIVERSE_EVIDENCE")
        else:
            coverage = HistoricalCoverage.FULL if not warnings else HistoricalCoverage.PARTIAL
        core = dict(
            as_of=as_of, venues=venues, market_type=market_type,
            selection=selection, knowledge_mode=knowledge_mode, quote_asset=quote,
            coverage=coverage, items=tuple(items),
            universe_policy_version=UNIVERSE_POLICY_VERSION,
            universe_policy_fingerprint=UNIVERSE_POLICY_FINGERPRINT,
        )
        return UniverseSnapshot(
            generated_at=generated_at,
            eligible_instrument_ids=tuple(x.instrument_id for x in items if x.eligibility is EligibilityState.ELIGIBLE),
            warnings=tuple(sorted(warnings)), fingerprint=fingerprint(core), **core,
        )

    async def survivorship_audit(
        self, *, historical_as_of: datetime, current_as_of: datetime,
        venues: tuple[Venue, ...], market_type: MarketType = MarketType.SPOT,
        knowledge_mode: KnowledgeMode = KnowledgeMode.VALIDATED_HISTORICAL,
    ) -> SurvivorshipAudit:
        historical = await self.get_universe(as_of=historical_as_of, venues=venues,
                                             market_type=market_type, knowledge_mode=knowledge_mode)
        current = await self.get_universe(as_of=current_as_of, venues=venues,
                                          market_type=market_type, knowledge_mode=knowledge_mode)
        old = {x.asset_id for x in historical.items if x.status_at_time is LifecycleStatus.TRADING}
        now = {x.asset_id for x in current.items if x.status_at_time is LifecycleStatus.TRADING}
        instruments = {x.instrument_id: x for x in await self.repository.list_instruments()}
        all_events = await self.repository.list_lifecycle(tuple(instruments))
        inactive = {
            instruments[event.instrument_id].asset_id
            for event in all_events
            if event.status in {LifecycleStatus.DELISTED, LifecycleStatus.INACTIVE}
            and event.effective_at <= current_as_of
            and (knowledge_mode is KnowledgeMode.VALIDATED_HISTORICAL
                 or (event.observed_at <= current_as_of and event.recorded_at <= current_as_of))
        }
        known_inactive = old & inactive
        unknown = old - now - known_inactive
        coverage = (HistoricalCoverage.FULL
                    if historical.coverage is current.coverage is HistoricalCoverage.FULL
                    else HistoricalCoverage.PARTIAL)
        return SurvivorshipAudit(
            historical_as_of=historical_as_of, current_as_of=current_as_of,
            assets_known_at_historical_t=len(old), assets_still_active_today=len(old & now),
            assets_later_delisted_or_inactive=len(known_inactive),
            assets_with_unknown_future_status=len(unknown),
            historical_universe_lost_percentage=((len(old - now) / len(old)) * 100 if old else None),
            missing_metadata_count=sum(x.quality is not EvidenceQuality.COMPLETE for x in historical.items),
            historical_snapshot_fingerprint=historical.fingerprint,
            current_snapshot_fingerprint=current.fingerprint, coverage=coverage,
            warnings=tuple(sorted(set(historical.warnings + current.warnings))),
        )
