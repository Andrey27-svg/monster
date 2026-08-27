from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from monster.common.fingerprint import fingerprint as make_fingerprint
from monster.runtime.models import IngestionMode


class EntityType(StrEnum):
    UNKNOWN = "UNKNOWN"
    EXCHANGE = "EXCHANGE"
    EXCHANGE_HOT_WALLET = "EXCHANGE_HOT_WALLET"
    EXCHANGE_COLD_WALLET = "EXCHANGE_COLD_WALLET"
    CUSTODIAN = "CUSTODIAN"
    ETF_OR_FUND = "ETF_OR_FUND"
    MARKET_MAKER = "MARKET_MAKER"
    BRIDGE = "BRIDGE"
    DEFI_PROTOCOL = "DEFI_PROTOCOL"
    TREASURY = "TREASURY"
    PROJECT_TEAM = "PROJECT_TEAM"
    FOUNDATION = "FOUNDATION"
    MINER = "MINER"
    VALIDATOR = "VALIDATOR"
    WHALE = "WHALE"
    VENTURE_FUND = "VENTURE_FUND"
    CONTRACT = "CONTRACT"
    BURN_ADDRESS = "BURN_ADDRESS"
    OTHER_KNOWN_SERVICE = "OTHER_KNOWN_SERVICE"


class ObservationType(StrEnum):
    LARGE_TRANSFER = "LARGE_TRANSFER"
    EXCHANGE_INFLOW = "EXCHANGE_INFLOW"
    EXCHANGE_OUTFLOW = "EXCHANGE_OUTFLOW"
    KNOWN_WALLET_INTERACTION = "KNOWN_WALLET_INTERACTION"
    STABLECOIN_MINT = "STABLECOIN_MINT"
    STABLECOIN_BURN = "STABLECOIN_BURN"
    STABLECOIN_EXCHANGE_FLOW = "STABLECOIN_EXCHANGE_FLOW"
    DORMANT_COIN_MOVEMENT = "DORMANT_COIN_MOVEMENT"
    PROTOCOL_FLOW = "PROTOCOL_FLOW"
    BRIDGE_MOVEMENT = "BRIDGE_MOVEMENT"
    HOLDER_CONCENTRATION_CHANGE = "HOLDER_CONCENTRATION_CHANGE"


class TransferDirection(StrEnum):
    UNKNOWN = "UNKNOWN"
    WALLET_TO_WALLET = "WALLET_TO_WALLET"
    WALLET_TO_EXCHANGE = "WALLET_TO_EXCHANGE"
    EXCHANGE_TO_WALLET = "EXCHANGE_TO_WALLET"
    EXCHANGE_TO_EXCHANGE = "EXCHANGE_TO_EXCHANGE"
    MINT = "MINT"
    BURN = "BURN"
    BRIDGE_IN = "BRIDGE_IN"
    BRIDGE_OUT = "BRIDGE_OUT"


class DataQuality(StrEnum):
    GOOD = "GOOD"
    PARTIAL = "PARTIAL"
    LOW = "LOW"
    CONFLICT = "CONFLICT"
    UNAVAILABLE = "UNAVAILABLE"


class IntelligenceHealth(StrEnum):
    HEALTHY = "HEALTHY"
    PARTIAL = "PARTIAL"
    DEGRADED = "DEGRADED"
    UNAVAILABLE = "UNAVAILABLE"


class FlowState(StrEnum):
    STRONG_NET_INFLOW = "STRONG_NET_INFLOW"
    NET_INFLOW = "NET_INFLOW"
    NEUTRAL = "NEUTRAL"
    NET_OUTFLOW = "NET_OUTFLOW"
    STRONG_NET_OUTFLOW = "STRONG_NET_OUTFLOW"
    UNKNOWN = "UNKNOWN"


class EventType(StrEnum):
    TOKEN_UNLOCK = "TOKEN_UNLOCK"
    TGE = "TGE"
    LISTING = "LISTING"
    DELISTING = "DELISTING"
    NETWORK_UPGRADE = "NETWORK_UPGRADE"
    HARD_FORK = "HARD_FORK"
    HALVING = "HALVING"
    GOVERNANCE_VOTE = "GOVERNANCE_VOTE"
    TOKENOMICS_CHANGE = "TOKENOMICS_CHANGE"
    EMISSION_CHANGE = "EMISSION_CHANGE"
    STAKING_CHANGE = "STAKING_CHANGE"
    MAINNET_LAUNCH = "MAINNET_LAUNCH"
    TESTNET_LAUNCH = "TESTNET_LAUNCH"
    AIRDROP = "AIRDROP"
    ETF_EVENT = "ETF_EVENT"
    COURT_DECISION = "COURT_DECISION"
    REGULATORY_DECISION = "REGULATORY_DECISION"
    FOMC = "FOMC"
    CPI = "CPI"
    RATE_DECISION = "RATE_DECISION"
    PRESIDENT_SPEECH = "PRESIDENT_SPEECH"
    CENTRAL_BANK_SPEECH = "CENTRAL_BANK_SPEECH"
    REGULATOR_SPEECH = "REGULATOR_SPEECH"
    GOVERNMENT_ANNOUNCEMENT = "GOVERNMENT_ANNOUNCEMENT"
    PROJECT_ANNOUNCEMENT = "PROJECT_ANNOUNCEMENT"
    OTHER_MATERIAL_EVENT = "OTHER_MATERIAL_EVENT"


class ExpectedDirection(StrEnum):
    POSITIVE = "POSITIVE"
    NEGATIVE = "NEGATIVE"
    MIXED = "MIXED"
    UNKNOWN = "UNKNOWN"


class CalendarEventStatus(StrEnum):
    SCHEDULED = "SCHEDULED"
    CONFIRMED = "CONFIRMED"
    DELAYED = "DELAYED"
    CANCELLED = "CANCELLED"
    COMPLETED = "COMPLETED"


class Sentiment(StrEnum):
    POSITIVE = "POSITIVE"
    NEGATIVE = "NEGATIVE"
    MIXED = "MIXED"
    NEUTRAL = "NEUTRAL"
    UNKNOWN = "UNKNOWN"


class InfluenceEntityType(StrEnum):
    GOVERNMENT_OFFICIAL = "GOVERNMENT_OFFICIAL"
    REGULATOR = "REGULATOR"
    CENTRAL_BANK = "CENTRAL_BANK"
    EXCHANGE = "EXCHANGE"
    EXCHANGE_EXECUTIVE = "EXCHANGE_EXECUTIVE"
    ETF_PROVIDER = "ETF_PROVIDER"
    INVESTMENT_FUND = "INVESTMENT_FUND"
    MARKET_MAKER = "MARKET_MAKER"
    MINING_COMPANY = "MINING_COMPANY"
    STABLECOIN_ISSUER = "STABLECOIN_ISSUER"
    PROTOCOL_FOUNDATION = "PROTOCOL_FOUNDATION"
    CORE_DEVELOPER = "CORE_DEVELOPER"
    VENTURE_FUND = "VENTURE_FUND"
    CUSTODIAN = "CUSTODIAN"
    PUBLIC_COMPANY = "PUBLIC_COMPANY"
    MAJOR_WHALE = "MAJOR_WHALE"
    INFLUENCER = "INFLUENCER"


class InfluenceMechanism(StrEnum):
    POPULARITY = "POPULARITY"
    REGULATORY_POWER = "REGULATORY_POWER"
    CAPITAL_POWER = "CAPITAL_POWER"
    TECHNICAL_CONTROL = "TECHNICAL_CONTROL"
    LIQUIDITY_POWER = "LIQUIDITY_POWER"
    MARKET_ATTENTION = "MARKET_ATTENTION"


class ClaimStatus(StrEnum):
    CLAIMED = "CLAIMED"
    VERIFIED = "VERIFIED"
    CONTRADICTED = "CONTRADICTED"
    OUTDATED = "OUTDATED"
    UNKNOWN = "UNKNOWN"


class UnlockRiskState(StrEnum):
    LOW = "LOW"
    MODERATE = "MODERATE"
    HIGH = "HIGH"
    EXTREME = "EXTREME"
    UNKNOWN = "UNKNOWN"


class SourceReliabilityCategory(StrEnum):
    PRIMARY_OFFICIAL = "PRIMARY_OFFICIAL"
    BLOCKCHAIN_NATIVE = "BLOCKCHAIN_NATIVE"
    EXCHANGE_OFFICIAL = "EXCHANGE_OFFICIAL"
    REGULATOR_OFFICIAL = "REGULATOR_OFFICIAL"
    PROJECT_OFFICIAL = "PROJECT_OFFICIAL"
    AUDITOR = "AUDITOR"
    REPUTABLE_NEWS = "REPUTABLE_NEWS"
    ANALYTICS_PROVIDER = "ANALYTICS_PROVIDER"
    COMMUNITY = "COMMUNITY"
    SOCIAL = "SOCIAL"
    UNKNOWN = "UNKNOWN"


class SourceAccessClass(StrEnum):
    FREE_PUBLIC = "FREE_PUBLIC"
    FREE_WITH_RATE_LIMIT = "FREE_WITH_RATE_LIMIT"
    API_KEY_REQUIRED = "API_KEY_REQUIRED"
    PAID = "PAID"
    UNAVAILABLE = "UNAVAILABLE"


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        raise ValueError("research intelligence timestamps must be timezone-aware")
    return value.astimezone(UTC)


class ImmutableResearchModel(BaseModel):
    model_config = ConfigDict(frozen=True)

    fingerprint: str = ""

    @model_validator(mode="after")
    def set_or_verify_fingerprint(self):
        expected = make_fingerprint(self.model_dump(mode="python", exclude={"fingerprint"}))
        if self.fingerprint and self.fingerprint != expected:
            raise ValueError("immutable evidence fingerprint mismatch")
        object.__setattr__(self, "fingerprint", expected)
        return self


class PointInTimeEvidence(ImmutableResearchModel):
    observed_at: datetime
    recorded_at: datetime
    ingestion_mode: IngestionMode
    source: str
    source_reference: str
    provenance: tuple[str, ...] = ()
    confidence: float = Field(default=0.5, ge=0, le=1)
    data_quality: DataQuality = DataQuality.PARTIAL

    _times = field_validator("observed_at", "recorded_at")(_utc)

    @model_validator(mode="after")
    def temporal_order(self):
        if self.observed_at > self.recorded_at:
            raise ValueError("observed_at cannot be after recorded_at")
        return self


class OnChainObservation(PointInTimeEvidence):
    observation_type: ObservationType
    chain: str
    asset_id: str
    token: str
    tx_hash: str
    block_height: int = Field(ge=0)
    block_timestamp: datetime
    amount: Decimal = Field(gt=0)
    amount_usd_estimate: Decimal | None = Field(default=None, ge=0)
    from_address: str | None = None
    to_address: str | None = None
    from_entity: str | None = None
    to_entity: str | None = None
    direction: TransferDirection = TransferDirection.UNKNOWN
    mapping_fingerprints: tuple[str, ...] = ()

    _block_time = field_validator("block_timestamp")(_utc)

    @model_validator(mode="after")
    def no_future_chain_evidence(self):
        if self.block_timestamp > self.observed_at:
            raise ValueError("future chain evidence is not observable yet")
        return self


class EntityMapping(ImmutableResearchModel):
    address: str
    chain: str
    entity_id: str
    entity_name: str
    entity_type: EntityType
    source: str
    source_reference: str
    confidence: float = Field(ge=0, le=1)
    effective_from: datetime
    effective_to: datetime | None = None
    observed_at: datetime
    verified_at: datetime
    recorded_at: datetime
    corrects_fingerprint: str | None = None

    _times = field_validator(
        "effective_from", "effective_to", "observed_at", "verified_at", "recorded_at"
    )(_utc)

    @model_validator(mode="after")
    def valid_mapping_times(self):
        if self.effective_to is not None and self.effective_to <= self.effective_from:
            raise ValueError("effective_to must be after effective_from")
        if self.observed_at > self.verified_at or self.verified_at > self.recorded_at:
            raise ValueError("mapping observation/verification order is invalid")
        return self


class ExchangeFlowObservation(PointInTimeEvidence):
    asset_id: str
    exchange: str
    inflow: Decimal = Field(ge=0)
    outflow: Decimal = Field(ge=0)
    netflow: Decimal
    interval: str
    interval_start: datetime
    interval_end: datetime
    coverage: float = Field(ge=0, le=1)
    state: FlowState = FlowState.UNKNOWN

    _interval_times = field_validator("interval_start", "interval_end")(_utc)

    @model_validator(mode="after")
    def netflow_matches(self):
        if self.netflow != self.inflow - self.outflow:
            raise ValueError("exchange netflow must equal inflow minus outflow")
        if self.interval_end <= self.interval_start:
            raise ValueError("flow interval must be positive")
        return self


class WhaleThresholdPolicy(ImmutableResearchModel):
    version: str = "whale-threshold-v1"
    large_transfer_usd: Decimal = Field(default=Decimal("1000000"), gt=0)
    strong_flow_usd: Decimal = Field(default=Decimal("10000000"), gt=0)
    source: str = "fixed-research-policy"
    optimized_for_pnl: bool = False


class WhaleActivitySnapshot(PointInTimeEvidence):
    asset_id: str
    as_of: datetime
    window: str
    large_transfer_count: int = Field(ge=0)
    large_transfer_notional: Decimal = Field(ge=0)
    exchange_deposit_notional: Decimal = Field(ge=0)
    exchange_withdrawal_notional: Decimal = Field(ge=0)
    known_whale_accumulation: Decimal = Field(ge=0)
    known_whale_distribution: Decimal = Field(ge=0)
    dormant_coin_activity: Decimal = Field(ge=0)
    concentration_change: Decimal | None = None
    top_entity_activity: tuple[dict[str, Any], ...] = ()
    coverage: float = Field(ge=0, le=1)
    threshold_policy_fingerprint: str
    evidence_fingerprints: tuple[str, ...] = ()

    _as_of = field_validator("as_of")(_utc)


class StablecoinCapitalFlow(PointInTimeEvidence):
    asset_id: str
    chain: str
    interval_start: datetime
    interval_end: datetime
    mint: Decimal = Field(ge=0)
    burn: Decimal = Field(ge=0)
    exchange_inflow: Decimal = Field(ge=0)
    exchange_outflow: Decimal = Field(ge=0)
    cross_chain_bridge_flow: Decimal = Decimal("0")
    circulating_supply_change: Decimal | None = None
    chain_distribution_change: Decimal | None = None
    coverage: float = Field(ge=0, le=1)

    _interval = field_validator("interval_start", "interval_end")(_utc)


class CrossChainFlowObservation(PointInTimeEvidence):
    source_chain: str
    destination_chain: str
    asset_id: str
    bridge_protocol: str
    amount: Decimal = Field(gt=0)
    usd_estimate: Decimal | None = Field(default=None, ge=0)
    event_time: datetime
    internal_routing_possible: bool = True

    _event_time = field_validator("event_time")(_utc)

    @model_validator(mode="after")
    def event_is_visible(self):
        if self.event_time > self.observed_at:
            raise ValueError("future cross-chain evidence is not observable yet")
        if self.source_chain == self.destination_chain:
            raise ValueError("cross-chain flow requires distinct chains")
        return self


class EventCalendarEntry(PointInTimeEvidence):
    event_id: str
    asset_ids: tuple[str, ...] = ()
    affected_chains: tuple[str, ...] = ()
    affected_entities: tuple[str, ...] = ()
    event_type: EventType
    scheduled_at: datetime
    announced_at: datetime | None = None
    expected_direction: ExpectedDirection = ExpectedDirection.UNKNOWN
    expected_mechanism: str
    supply_impact: str | None = None
    demand_impact: str | None = None
    uncertainty: float = Field(default=1, ge=0, le=1)
    status: CalendarEventStatus = CalendarEventStatus.SCHEDULED
    supersedes_fingerprint: str | None = None

    _event_times = field_validator("scheduled_at", "announced_at")(_utc)

    @model_validator(mode="after")
    def announcement_is_known(self):
        if self.announced_at is not None and self.announced_at > self.observed_at:
            raise ValueError("event cannot be observed before announcement")
        return self


class EventImpactObservation(PointInTimeEvidence):
    event_id: str
    asset_id: str
    scheduled_at: datetime
    outcome_observed_at: datetime
    pre_event_price: Decimal | None = None
    post_event_price: Decimal | None = None
    volume_reaction: Decimal | None = None
    oi_reaction: Decimal | None = None
    funding_reaction: Decimal | None = None
    breadth_reaction: Decimal | None = None
    whale_flow_reaction: Decimal | None = None
    relative_strength_reaction: Decimal | None = None
    volatility_reaction: Decimal | None = None
    market_regime: str | None = None
    surprise_level: Decimal | None = None
    already_priced_in: bool | None = None
    abnormal_return: Decimal | None = None
    benchmark_return: Decimal | None = None

    _outcome_times = field_validator("scheduled_at", "outcome_observed_at")(_utc)

    @model_validator(mode="after")
    def outcome_cannot_precede_event(self):
        if self.outcome_observed_at < self.scheduled_at:
            raise ValueError("event outcome cannot be known before scheduled event")
        if self.outcome_observed_at > self.observed_at:
            raise ValueError("event outcome was not observed yet")
        return self


class RealtimeNewsImpact(PointInTimeEvidence):
    news_id: str
    published_at: datetime
    entities: tuple[str, ...] = ()
    asset_ids: tuple[str, ...] = ()
    topic: str
    sentiment: Sentiment = Sentiment.UNKNOWN
    importance: float = Field(ge=0, le=1)
    credibility: float = Field(ge=0, le=1)
    novelty: float = Field(ge=0, le=1)
    direct: bool
    expected_mechanism: str
    current_market_reaction: str | None = None
    confirmation_or_divergence: str | None = None

    _published = field_validator("published_at")(_utc)

    @model_validator(mode="after")
    def publication_is_visible(self):
        if self.published_at > self.observed_at:
            raise ValueError("news cannot be observed before publication")
        return self


class InfluenceEntity(ImmutableResearchModel):
    entity_id: str
    name: str
    entity_type: InfluenceEntityType
    jurisdiction: str | None = None
    related_assets: tuple[str, ...] = ()
    related_chains: tuple[str, ...] = ()
    influence_mechanisms: tuple[InfluenceMechanism, ...]
    historical_relevance: tuple[str, ...] = ()
    source: str
    source_reference: str
    confidence: float = Field(ge=0, le=1)
    observed_at: datetime
    last_verified_at: datetime
    supersedes_fingerprint: str | None = None

    _times = field_validator("observed_at", "last_verified_at")(_utc)

    @model_validator(mode="after")
    def verification_is_not_historical_rewrite(self):
        if self.last_verified_at < self.observed_at:
            raise ValueError("influence verification cannot precede observation")
        return self


class ProjectDocumentVersion(ImmutableResearchModel):
    project_id: str
    asset_id: str
    document_title: str
    version: str
    publication_date: datetime | None = None
    source_reference: str
    observed_at: datetime
    recorded_at: datetime
    content_hash: str
    supersedes_fingerprint: str | None = None
    provenance: tuple[str, ...] = ()
    full_document_stored: bool = False

    _times = field_validator("publication_date", "observed_at", "recorded_at")(_utc)

    @model_validator(mode="after")
    def document_is_observable(self):
        if self.observed_at > self.recorded_at:
            raise ValueError("document observation cannot follow recording")
        if self.publication_date is not None and self.publication_date > self.observed_at:
            raise ValueError("document cannot be observed before publication")
        if self.full_document_stored:
            raise ValueError("Phase 9.5 stores metadata/facts, not full documents")
        return self


class WhitepaperFact(ImmutableResearchModel):
    document_fingerprint: str
    project_id: str
    asset_id: str
    fact_type: str
    value: Any
    claim_status: ClaimStatus = ClaimStatus.CLAIMED
    source_reference: str
    observed_at: datetime
    recorded_at: datetime
    supersedes_fingerprint: str | None = None

    _times = field_validator("observed_at", "recorded_at")(_utc)

    @model_validator(mode="after")
    def fact_is_recorded_after_observation(self):
        if self.observed_at > self.recorded_at:
            raise ValueError("whitepaper fact observation cannot follow recording")
        return self


class TokenomicsSnapshot(PointInTimeEvidence):
    project_id: str
    asset_id: str
    as_of: datetime
    max_supply: Decimal | None = Field(default=None, ge=0)
    circulating_supply: Decimal | None = Field(default=None, ge=0)
    total_supply: Decimal | None = Field(default=None, ge=0)
    inflation_rate: Decimal | None = None
    emission_schedule: str | None = None
    upcoming_unlocks: tuple[str, ...] = ()
    insider_allocation: Decimal | None = None
    treasury_allocation: Decimal | None = None
    staking_share: Decimal | None = None
    burn_mechanism: str | None = None
    distribution_concentration: Decimal | None = None
    circulating_ratio: Decimal | None = None
    conflicting_sources: tuple[str, ...] = ()

    _as_of = field_validator("as_of")(_utc)

    @model_validator(mode="after")
    def ratios_and_conflicts(self):
        if self.as_of > self.observed_at:
            raise ValueError("tokenomics as_of cannot be after observation")
        if self.max_supply and self.circulating_supply and self.circulating_supply > self.max_supply:
            raise ValueError("circulating supply cannot exceed max supply")
        if self.conflicting_sources and self.data_quality is not DataQuality.CONFLICT:
            raise ValueError("conflicting tokenomics sources require CONFLICT quality")
        return self


class UnlockEvent(PointInTimeEvidence):
    unlock_id: str
    asset_id: str
    amount: Decimal = Field(gt=0)
    circulating_supply: Decimal | None = Field(default=None, gt=0)
    total_supply: Decimal | None = Field(default=None, gt=0)
    percent_circulating_supply: Decimal | None = Field(default=None, ge=0)
    percent_total_supply: Decimal | None = Field(default=None, ge=0)
    recipient_category: str
    unlock_date: datetime
    vesting_source: str
    market_daily_volume: Decimal | None = Field(default=None, ge=0)
    market_liquidity_context: str | None = None
    risk_state: UnlockRiskState = UnlockRiskState.UNKNOWN
    threshold_policy_version: str = "unlock-risk-v1"

    _unlock_date = field_validator("unlock_date")(_utc)

    @model_validator(mode="after")
    def percentages_match(self):
        if self.circulating_supply is not None:
            expected = self.amount / self.circulating_supply * 100
            if self.percent_circulating_supply != expected:
                raise ValueError("unlock circulating percentage mismatch")
        if self.total_supply is not None:
            expected = self.amount / self.total_supply * 100
            if self.percent_total_supply != expected:
                raise ValueError("unlock total percentage mismatch")
        return self


class SourceAuditRecord(ImmutableResearchModel):
    provider: str
    access_class: SourceAccessClass
    source_category: SourceReliabilityCategory
    chains: tuple[str, ...] = ()
    assets: tuple[str, ...] = ()
    historical_depth: str
    real_time_capability: str
    rate_limits: str
    licensing_terms_concerns: str
    cost: str
    reliability: str
    point_in_time_usefulness: str
    activated: bool = False
    checked_at: datetime
    source_reference: str

    _checked = field_validator("checked_at")(_utc)


class CoverageSummary(ImmutableResearchModel):
    configured_assets: tuple[str, ...]
    supported_assets: tuple[str, ...]
    valid_assets: tuple[str, ...]
    unsupported_assets: tuple[str, ...]
    denominator_explanation: str


class IntelligenceStatus(ImmutableResearchModel):
    health: IntelligenceHealth
    affects_financial_readiness: bool = False
    workers: int = 0
    observations: int = 0
    source_failures: tuple[str, ...] = ()
    coverage: CoverageSummary
    capability_coverage: dict[str, CoverageSummary] = Field(default_factory=dict)
    gpu_enabled: bool = False


EvidenceValue = (
    OnChainObservation
    | ExchangeFlowObservation
    | WhaleActivitySnapshot
    | StablecoinCapitalFlow
    | CrossChainFlowObservation
    | EventCalendarEntry
    | EventImpactObservation
    | RealtimeNewsImpact
    | TokenomicsSnapshot
    | UnlockEvent
    | WhitepaperFact
)


EVIDENCE_TYPES: dict[str, type[EvidenceValue]] = {
    cls.__name__: cls
    for cls in (
        OnChainObservation,
        ExchangeFlowObservation,
        WhaleActivitySnapshot,
        StablecoinCapitalFlow,
        CrossChainFlowObservation,
        EventCalendarEntry,
        EventImpactObservation,
        RealtimeNewsImpact,
        TokenomicsSnapshot,
        UnlockEvent,
        WhitepaperFact,
    )
}
