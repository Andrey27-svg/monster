from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from monster.onchain.classification import classify_transfer
from monster.onchain.models import (
    CalendarEventStatus,
    CoverageSummary,
    DataQuality,
    EntityType,
    EventCalendarEntry,
    EventImpactObservation,
    EvidenceValue,
    ExchangeFlowObservation,
    FlowState,
    InfluenceEntity,
    IngestionMode,
    IntelligenceHealth,
    IntelligenceStatus,
    ObservationType,
    OnChainObservation,
    ProjectDocumentVersion,
    StablecoinCapitalFlow,
    TokenomicsSnapshot,
    TransferDirection,
    UnlockEvent,
    UnlockRiskState,
    WhaleActivitySnapshot,
    WhaleThresholdPolicy,
    WhitepaperFact,
)
from monster.onchain.repository import ResearchIntelligenceRepository


DEFAULT_ASSET_MAP = {
    "BTC/USDT": "bitcoin",
    "ETH/USDT": "ethereum",
    "SOL/USDT": "solana",
    "BNB/USDT": "binancecoin",
    "XRP/USDT": "xrp",
    "DOGE/USDT": "dogecoin",
    "ADA/USDT": "cardano",
    "AVAX/USDT": "avalanche-2",
    "LINK/USDT": "chainlink",
    "DOT/USDT": "polkadot",
    "LTC/USDT": "litecoin",
    "BCH/USDT": "bitcoin-cash",
}


def _utc_now() -> datetime:
    return datetime.now(UTC)


def build_unlock_event(**values) -> UnlockEvent:
    payload = dict(values)
    amount = Decimal(str(payload.pop("amount")))
    circulating = payload.pop("circulating_supply", None)
    total = payload.pop("total_supply", None)
    circulating = Decimal(str(circulating)) if circulating is not None else None
    total = Decimal(str(total)) if total is not None else None
    pct_circulating = amount / circulating * 100 if circulating else None
    pct_total = amount / total * 100 if total else None
    risk = UnlockRiskState.UNKNOWN
    if pct_circulating is not None:
        risk = (
            UnlockRiskState.EXTREME if pct_circulating >= 10
            else UnlockRiskState.HIGH if pct_circulating >= 5
            else UnlockRiskState.MODERATE if pct_circulating >= 1
            else UnlockRiskState.LOW
        )
    return UnlockEvent(
        **payload,
        amount=amount,
        circulating_supply=circulating,
        total_supply=total,
        percent_circulating_supply=pct_circulating,
        percent_total_supply=pct_total,
        risk_state=risk,
    )


class ResearchIntelligenceService:
    """Read/derive-only evidence layer with a strict observed-at firewall."""

    def __init__(
        self,
        repository: ResearchIntelligenceRepository,
        *,
        configured_symbols: tuple[str, ...],
        asset_map: dict[str, str] | None = None,
        threshold_policy: WhaleThresholdPolicy | None = None,
    ) -> None:
        self.repository = repository
        self.configured_symbols = configured_symbols
        self.asset_map = dict(asset_map or DEFAULT_ASSET_MAP)
        self.threshold_policy = threshold_policy or WhaleThresholdPolicy()

    def asset_id(self, symbol: str) -> str:
        try:
            return self.asset_map[symbol.upper()]
        except KeyError as exc:
            raise KeyError(f"unsupported configured symbol: {symbol}") from exc

    async def ingest_transfer(self, value: OnChainObservation) -> OnChainObservation:
        classified = await classify_transfer(self.repository, value)
        await self.repository.append_evidence(classified)
        return classified

    async def visible_evidence(
        self, asset_id: str, *, as_of: datetime
    ) -> tuple[EvidenceValue, ...]:
        return await self.repository.list_evidence(asset_id=asset_id, as_of=as_of)

    async def onchain(self, symbol: str, *, as_of: datetime | None = None) -> dict:
        current = as_of or _utc_now()
        asset = self.asset_id(symbol)
        values = await self.visible_evidence(asset, as_of=current)
        rows = [item for item in values if isinstance(
            item, (OnChainObservation, ExchangeFlowObservation,
                   StablecoinCapitalFlow)
        )]
        return self._response(symbol, asset, current, rows)

    async def whale_snapshot(
        self, symbol: str, *, as_of: datetime | None = None,
        window: timedelta = timedelta(hours=24),
    ) -> WhaleActivitySnapshot:
        current = as_of or _utc_now()
        asset = self.asset_id(symbol)
        values = [
            item for item in await self.visible_evidence(asset, as_of=current)
            if isinstance(item, OnChainObservation)
            and item.block_timestamp >= current - window
        ]
        mappings = await self.repository.list_entity_mappings(as_of=current)
        entity_types = {item.entity_id: item.entity_type for item in mappings}

        def notional(item: OnChainObservation) -> Decimal:
            return item.amount_usd_estimate or Decimal("0")

        large = [
            item for item in values
            if item.amount_usd_estimate is not None
            and item.amount_usd_estimate >= self.threshold_policy.large_transfer_usd
        ]
        deposits = [item for item in values if item.direction is TransferDirection.WALLET_TO_EXCHANGE]
        withdrawals = [item for item in values if item.direction is TransferDirection.EXCHANGE_TO_WALLET]
        # Only explicitly labelled whales contribute to whale accumulation/distribution.
        accumulation = sum((
            notional(item) for item in values
            if item.to_entity and entity_types.get(item.to_entity) is EntityType.WHALE
        ), Decimal("0"))
        distribution = sum((
            notional(item) for item in values
            if item.from_entity and entity_types.get(item.from_entity) is EntityType.WHALE
        ), Decimal("0"))
        observed = max((item.observed_at for item in values), default=current)
        return WhaleActivitySnapshot(
            asset_id=asset, as_of=current, window=f"{int(window.total_seconds())}s",
            large_transfer_count=len(large),
            large_transfer_notional=sum(map(notional, large), Decimal("0")),
            exchange_deposit_notional=sum(map(notional, deposits), Decimal("0")),
            exchange_withdrawal_notional=sum(map(notional, withdrawals), Decimal("0")),
            known_whale_accumulation=accumulation,
            known_whale_distribution=distribution,
            dormant_coin_activity=sum((
                notional(item) for item in values
                if item.observation_type is ObservationType.DORMANT_COIN_MOVEMENT
            ), Decimal("0")),
            concentration_change=None, top_entity_activity=(),
            coverage=Decimal("1") if values else Decimal("0"),
            threshold_policy_fingerprint=self.threshold_policy.fingerprint,
            evidence_fingerprints=tuple(item.fingerprint for item in values),
            observed_at=observed, recorded_at=current,
            ingestion_mode=(IngestionMode.RECONSTRUCTED if values else IngestionMode.LIVE_OBSERVED),
            source="derived-onchain-evidence",
            source_reference="monster://onchain/whale-snapshot",
            provenance=tuple(item.fingerprint for item in values),
            confidence=0.8 if values else 0,
            data_quality=DataQuality.GOOD if values else DataQuality.UNAVAILABLE,
        )

    async def whales(self, symbol: str, *, as_of: datetime | None = None) -> dict:
        snapshot = await self.whale_snapshot(symbol, as_of=as_of)
        return snapshot.model_dump(mode="json")

    async def events(
        self, *, symbol: str | None = None, as_of: datetime | None = None
    ) -> tuple[EventCalendarEntry, ...]:
        current = as_of or _utc_now()
        asset = self.asset_id(symbol) if symbol else None
        values = await self.repository.list_evidence(asset_id=asset, as_of=current)
        revisions: dict[str, EventCalendarEntry] = {}
        for item in values:
            if isinstance(item, EventCalendarEntry):
                previous = revisions.get(item.event_id)
                if previous is None or (item.observed_at, item.fingerprint) > (
                    previous.observed_at, previous.fingerprint
                ):
                    revisions[item.event_id] = item
        return tuple(sorted(revisions.values(), key=lambda item: (item.scheduled_at, item.event_id)))

    async def event_impacts(
        self, event_id: str, *, as_of: datetime
    ) -> tuple[EventImpactObservation, ...]:
        values = await self.repository.list_evidence(as_of=as_of)
        return tuple(
            item for item in values
            if isinstance(item, EventImpactObservation)
            and item.event_id == event_id
            and item.outcome_observed_at <= as_of
        )

    async def influence(
        self, symbol: str, *, as_of: datetime | None = None
    ) -> tuple[InfluenceEntity, ...]:
        return await self.repository.list_influence(
            asset_id=self.asset_id(symbol), as_of=as_of or _utc_now()
        )

    async def tokenomics(
        self, symbol: str, *, as_of: datetime | None = None
    ) -> TokenomicsSnapshot | None:
        values = await self.visible_evidence(
            self.asset_id(symbol), as_of=as_of or _utc_now()
        )
        return max(
            (item for item in values if isinstance(item, TokenomicsSnapshot)),
            key=lambda item: (item.as_of, item.observed_at, item.fingerprint),
            default=None,
        )

    async def unlocks(
        self, symbol: str, *, as_of: datetime | None = None
    ) -> tuple[UnlockEvent, ...]:
        values = await self.visible_evidence(
            self.asset_id(symbol), as_of=as_of or _utc_now()
        )
        return tuple(item for item in values if isinstance(item, UnlockEvent))

    async def whitepaper(
        self, symbol: str, *, as_of: datetime | None = None
    ) -> dict:
        current = as_of or _utc_now()
        asset = self.asset_id(symbol)
        documents = await self.repository.list_documents(asset_id=asset, as_of=current)
        evidence = await self.visible_evidence(asset, as_of=current)
        facts = [item for item in evidence if isinstance(item, WhitepaperFact)]
        return {
            "symbol": symbol.upper(), "asset_id": asset, "as_of": current,
            "documents": [item.model_dump(mode="json") for item in documents],
            "facts": [item.model_dump(mode="json") for item in facts],
            "interpretation": "project claims, not independently verified truth",
        }

    async def status(self) -> IntelligenceStatus:
        configured = tuple(self.asset_map.get(item, item) for item in self.configured_symbols)
        evidence = await self.repository.list_evidence()
        valid = tuple(sorted({asset for item in evidence for asset in self._assets(item)}))
        supported = tuple(sorted(set(valid)))
        unsupported = tuple(item for item in configured if item not in supported)
        coverage = CoverageSummary(
            configured_assets=configured,
            supported_assets=supported,
            valid_assets=valid,
            unsupported_assets=unsupported,
            denominator_explanation=(
                f"{len(supported)} supported assets / {len(configured)} configured assets; "
                "this is not coverage of the whole crypto industry"
            ),
        )
        influence = await self.repository.list_influence()
        documents = await self.repository.list_documents()

        def capability(name: str, assets: set[str]) -> CoverageSummary:
            values = tuple(sorted(assets.intersection(configured)))
            return CoverageSummary(
                configured_assets=configured, supported_assets=values,
                valid_assets=values,
                unsupported_assets=tuple(item for item in configured if item not in values),
                denominator_explanation=(
                    f"{len(values)} valid {name} assets / {len(configured)} configured "
                    "pilot assets; this is not coverage of the whole crypto industry"
                ),
            )

        capability_coverage = {
            "onchain": capability("on-chain", {
                asset for item in evidence
                if isinstance(item, (OnChainObservation, ExchangeFlowObservation,
                                     StablecoinCapitalFlow))
                for asset in self._assets(item)
            }),
            "events": capability("event", {
                asset for item in evidence if isinstance(item, EventCalendarEntry)
                for asset in self._assets(item)
            }),
            "tokenomics": capability("tokenomics", {
                asset for item in evidence if isinstance(item, (TokenomicsSnapshot, UnlockEvent))
                for asset in self._assets(item)
            }),
            "whitepaper": capability("whitepaper", {
                *(item.asset_id for item in documents),
                *(asset for item in evidence if isinstance(item, WhitepaperFact)
                  for asset in self._assets(item)),
            }),
            "influence": capability("influence", {
                asset for item in influence for asset in item.related_assets
            }),
        }
        full_capability = all(
            not value.unsupported_assets for value in capability_coverage.values()
        )
        health = (IntelligenceHealth.UNAVAILABLE if not evidence and not influence and not documents
                  else IntelligenceHealth.HEALTHY if full_capability
                  else IntelligenceHealth.PARTIAL)
        return IntelligenceStatus(
            health=health, workers=0, observations=len(evidence), coverage=coverage,
            capability_coverage=capability_coverage,
        )

    @staticmethod
    def _assets(value: EvidenceValue) -> tuple[str, ...]:
        if hasattr(value, "asset_id"):
            return (value.asset_id,)
        return tuple(getattr(value, "asset_ids", ()))

    @staticmethod
    def _response(symbol: str, asset: str, as_of: datetime, values: list) -> dict:
        return {
            "symbol": symbol.upper(), "asset_id": asset, "as_of": as_of,
            "observations": [item.model_dump(mode="json") for item in values],
            "observation_count": len(values),
            "financially_isolated": True,
        }
