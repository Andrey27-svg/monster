from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from statistics import pstdev

from monster.common.fingerprint import fingerprint
from monster.derivatives.models import (
    AgreementState,
    AnyObservation,
    BasisState,
    CoverageClass,
    CoverageMetric,
    DerivativesConfig,
    DerivativesDataType,
    DerivativesMarketState,
    DerivativesSnapshot,
    ExchangeAgreement,
    FundingObservation,
    FundingRateKind,
    FundingState,
    HealthState,
    DerivativesHealth,
    LeverageStressState,
    LiquidationObservation,
    LiquidationSide,
    LiquidationState,
    OIState,
    OpenInterestObservation,
    OpenInterestUnit,
    PriceObservation,
    ProvenanceMode,
    VenueDerivativesSnapshot,
)
from monster.derivatives.normalization import instrument_identity
from monster.market.models import Symbol
from monster.universe.models import Venue


ZERO = Decimal("0")


class DerivativesIngestError(ValueError):
    pass


class DerivativesService:
    """Bounded point-in-time evidence store with no financial dependencies."""

    def __init__(self, config: DerivativesConfig | None = None) -> None:
        self.config = config or DerivativesConfig()
        self._observations: list[AnyObservation] = []
        self._fingerprints: set[str] = set()
        self._latest_event: dict[tuple[Venue, Symbol, DerivativesDataType], datetime] = {}
        self.duplicates = 0
        self.out_of_order = 0
        self.invalid = 0

    @property
    def observations(self) -> tuple[AnyObservation, ...]:
        return tuple(self._observations)

    def ingest(self, observation: AnyObservation) -> bool:
        if observation.fingerprint in self._fingerprints:
            self.duplicates += 1
            return False
        key = (observation.venue, observation.symbol, observation.data_type)
        previous = self._latest_event.get(key)
        if previous is not None and observation.event_time < previous:
            self.out_of_order += 1
            return False
        self._fingerprints.add(observation.fingerprint)
        self._latest_event[key] = observation.event_time
        self._observations.append(observation)
        return True

    def ingest_many(self, observations: tuple[AnyObservation, ...] | list[AnyObservation]) -> int:
        # Providers may return descending history. Canonical ingestion is ascending.
        ordered = sorted(
            observations,
            key=lambda item: (
                item.venue.value, item.symbol.value, item.data_type.value,
                item.event_time, item.fingerprint,
            ),
        )
        return sum(self.ingest(item) for item in ordered)

    def prune(self, *, before: datetime) -> int:
        """Bound recurring in-memory history; fingerprints are rebuilt safely."""
        cutoff = _utc(before)
        kept = [item for item in self._observations if item.event_time >= cutoff]
        removed = len(self._observations) - len(kept)
        self._observations = kept
        self._fingerprints = {item.fingerprint for item in kept}
        self._latest_event = {}
        for item in kept:
            key = (item.venue, item.symbol, item.data_type)
            self._latest_event[key] = max(item.event_time, self._latest_event.get(key, item.event_time))
        return removed

    def snapshot(self, symbol: Symbol, *, as_of: datetime) -> DerivativesSnapshot:
        current = _utc(as_of)
        visible = [
            item for item in self._observations
            if item.symbol is symbol
            and item.observed_at <= current
            and item.event_time <= current
        ]
        venues = {
            venue.value: self._venue_snapshot(symbol, venue, current, visible)
            for venue in Venue
        }
        agreement = _agreement(venues)
        available = [
            value for value in venues.values()
            if value.market_state is not DerivativesMarketState.INSUFFICIENT_DATA
        ]
        state = (
            available[0].market_state
            if len(available) == 1
            else _aggregate_state(available, agreement)
            if available
            else DerivativesMarketState.INSUFFICIENT_DATA
        )
        coverage = (
            CoverageClass.UNAVAILABLE if not visible
            else CoverageClass.PARTIAL
            if len(available) < 2 or any(item.quality_warnings for item in venues.values())
            else CoverageClass.COMPLETE
        )
        warnings = tuple(sorted({warning for item in venues.values() for warning in item.quality_warnings}))
        semantic = {
            "snapshot_version": "derivatives-snapshot-v1",
            "config_version": self.config.version,
            "config_fingerprint": self.config.config_fingerprint,
            "symbol": symbol,
            "as_of": current,
            "venues": venues,
            "agreement": agreement,
            "market_state": state,
            "coverage": coverage,
            "quality_warnings": warnings,
        }
        return DerivativesSnapshot(
            **semantic, snapshot_fingerprint=fingerprint(semantic)
        )

    def _venue_snapshot(self, symbol, venue, as_of, visible):
        values = [item for item in visible if item.venue is venue]
        funding = sorted(
            (item for item in values if isinstance(item, FundingObservation)),
            key=lambda item: (item.event_time, item.fingerprint),
        )
        oi = sorted(
            (item for item in values if isinstance(item, OpenInterestObservation)),
            key=lambda item: (item.event_time, item.fingerprint),
        )
        prices = [item for item in values if isinstance(item, PriceObservation)]
        liquidations = [item for item in values if isinstance(item, LiquidationObservation)]
        current_funding = max(
            (item for item in funding if item.rate_kind is FundingRateKind.CURRENT_INDICATIVE),
            key=lambda item: item.event_time, default=None,
        )
        if current_funding is None:
            current_funding = max(funding, key=lambda item: item.event_time, default=None)
        settled = [item for item in funding if item.rate_kind is FundingRateKind.SETTLED]
        zscore = _zscore(settled, current_funding, self.config.minimum_funding_history)
        funding_value = current_funding.funding_rate if current_funding else None
        funding_state = _funding_state(funding_value, self.config)

        latest_oi = max(oi, key=lambda item: item.event_time, default=None)
        changes = {
            minutes: _oi_change(oi, latest_oi, minutes)
            for minutes in (5, 15, 60)
        }
        acceleration = (
            changes[5] - changes[15] / Decimal("3")
            if changes[5] is not None and changes[15] is not None
            else None
        )
        oi_state = _oi_state(changes[15] if changes[15] is not None else changes[5], self.config)

        spot = max(
            (item for item in prices if item.data_type is DerivativesDataType.SPOT_PRICE),
            key=lambda item: item.event_time, default=None,
        )
        perp = max(
            (item for item in prices if item.data_type is DerivativesDataType.PERPETUAL_PRICE),
            key=lambda item: item.event_time, default=None,
        )
        basis_abs = basis_pct = skew = None
        quality = []
        if spot is not None and perp is not None:
            skew = Decimal(str(abs((perp.event_time - spot.event_time).total_seconds())))
            if skew <= self.config.max_basis_skew_seconds:
                basis_abs = perp.price - spot.price
                basis_pct = (perp.price / spot.price - Decimal("1")) * Decimal("100")
            else:
                quality.append("BASIS_TIMESTAMP_SKEW_EXCEEDED")
        basis_state = _basis_state(basis_pct, self.config)

        window_start = as_of - timedelta(minutes=self.config.liquidation_window_minutes)
        recent_liq = [item for item in liquidations if item.event_time >= window_start]
        long_value = sum(
            (item.notional_estimate for item in recent_liq if item.side is LiquidationSide.LONG), ZERO
        )
        short_value = sum(
            (item.notional_estimate for item in recent_liq if item.side is LiquidationSide.SHORT), ZERO
        )
        total_liq = long_value + short_value
        imbalance = (short_value - long_value) / total_liq if total_liq > ZERO else None
        liquidation_state = _liquidation_state(long_value, short_value, imbalance, self.config)

        latest_observed = max((item.observed_at for item in values), default=None)
        if latest_observed is None:
            quality.append("VENUE_DATA_UNAVAILABLE")
        elif Decimal(str((as_of - latest_observed).total_seconds())) > self.config.stale_after_seconds:
            quality.append("VENUE_DATA_STALE")
        if not recent_liq:
            quality.append("LIQUIDATION_LIVE_WINDOW_UNAVAILABLE")
        if zscore is None:
            quality.append("FUNDING_ZSCORE_INSUFFICIENT_HISTORY")
        stress, stress_reasons = _stress(
            funding_state, changes[60], basis_state, liquidation_state, self.config
        )
        market_state, market_reasons = _market_state(
            funding_state, oi_state, changes[60], basis_state, liquidation_state, self.config
        )
        evidence = tuple(sorted(item.fingerprint for item in values))
        provenance = tuple(sorted({item.provenance for item in values}, key=lambda x: x.value))
        return VenueDerivativesSnapshot(
            venue=venue, instrument=instrument_identity(venue, symbol), as_of=as_of,
            funding_rate=funding_value, funding_zscore=zscore,
            funding_state=funding_state,
            open_interest=latest_oi.open_interest if latest_oi else None,
            oi_unit=latest_oi.unit if latest_oi else None,
            open_interest_notional=latest_oi.notional_value if latest_oi else None,
            oi_change_5m=changes[5], oi_change_15m=changes[15],
            oi_change_60m=changes[60], oi_acceleration=acceleration,
            oi_state=oi_state,
            futures_price=perp.price if perp else None,
            spot_price=spot.price if spot else None,
            basis_abs=basis_abs, basis_pct=basis_pct,
            basis_skew_seconds=skew, basis_state=basis_state,
            liquidation_long_notional=long_value if recent_liq else None,
            liquidation_short_notional=short_value if recent_liq else None,
            liquidation_imbalance=imbalance, liquidation_state=liquidation_state,
            leverage_stress=stress, market_state=market_state,
            reason_codes=tuple((*stress_reasons, *market_reasons)),
            provenance=provenance, evidence_fingerprints=evidence,
            quality_warnings=tuple(sorted(set(quality))),
        )

    def coverage(self, *, start: datetime, end: datetime,
                 symbols: tuple[Symbol, ...]) -> tuple[CoverageMetric, ...]:
        start, end = _utc(start), _utc(end)
        result = []
        for venue in Venue:
            for symbol in symbols:
                for data_type in (
                    DerivativesDataType.FUNDING,
                    DerivativesDataType.OPEN_INTEREST,
                    DerivativesDataType.LIQUIDATION,
                ):
                    values = [
                        item for item in self._observations
                        if item.venue is venue and item.symbol is symbol
                        and item.data_type is data_type
                        and start <= item.event_time <= end
                    ]
                    expected, denominator = _expected(data_type, values, start, end)
                    actual = len(values)
                    denominator_actual = (
                        sum(
                            isinstance(item, FundingObservation)
                            and item.rate_kind is FundingRateKind.SETTLED
                            for item in values
                        )
                        if data_type is DerivativesDataType.FUNDING
                        else actual
                    )
                    ratio = (
                        min(Decimal("1"), Decimal(denominator_actual) / expected)
                        if expected else None
                    )
                    missing = (
                        max(0, expected - denominator_actual)
                        if expected is not None else None
                    )
                    classification = (
                        CoverageClass.UNAVAILABLE if actual == 0
                        else CoverageClass.COMPLETE if ratio is not None and ratio >= Decimal("0.95")
                        else CoverageClass.PARTIAL
                    )
                    result.append(CoverageMetric(
                        venue=venue, symbol=symbol, data_type=data_type,
                        first_observation=min((item.event_time for item in values), default=None),
                        last_observation=max((item.event_time for item in values), default=None),
                        expected_observations=expected, actual_observations=actual,
                        live_observations=sum(item.provenance is ProvenanceMode.LIVE_OBSERVED for item in values),
                        backfilled_observations=sum(item.provenance is ProvenanceMode.BACKFILLED for item in values),
                        missing_periods=missing, denominator=denominator,
                        coverage_ratio=ratio, classification=classification,
                        warnings=(("EVENT_DRIVEN_DENOMINATOR_UNAVAILABLE",) if expected is None else ()),
                    ))
        return tuple(result)

    def health(self, *, as_of: datetime) -> DerivativesHealth:
        current = _utc(as_of)
        latest = max((item.observed_at for item in self._observations), default=None)
        venues = {item.venue for item in self._observations}
        warnings = []
        if latest is None:
            state = HealthState.UNAVAILABLE
            warnings.append("NO_DERIVATIVES_OBSERVATIONS")
        elif Decimal(str((current - latest).total_seconds())) > self.config.stale_after_seconds:
            state = HealthState.DEGRADED
            warnings.append("DERIVATIVES_OBSERVATIONS_STALE")
        elif len(venues) < 2:
            state = HealthState.PARTIAL
            warnings.append("SINGLE_VENUE_ONLY")
        else:
            state = HealthState.PARTIAL
            warnings.append("LIQUIDATION_HISTORY_UNAVAILABLE")
        return DerivativesHealth(
            state=state, last_observation=latest,
            observation_count=len(self._observations),
            venues_available=len(venues), warnings=tuple(warnings),
        )


def _utc(value):
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    return value.astimezone(UTC)


def _zscore(history, current, minimum):
    if current is None or len(history) < minimum:
        return None
    values = [float(item.funding_rate) for item in history]
    deviation = pstdev(values)
    if deviation == 0:
        return Decimal("0")
    mean = sum(values) / len(values)
    return Decimal(str((float(current.funding_rate) - mean) / deviation))


def _oi_change(history, current, minutes):
    if current is None or current.open_interest <= ZERO:
        return None
    cutoff = current.event_time - timedelta(minutes=minutes)
    prior = max((item for item in history if item.event_time <= cutoff), key=lambda x: x.event_time, default=None)
    if prior is None or prior.open_interest <= ZERO or prior.unit is not current.unit:
        return None
    return current.open_interest / prior.open_interest - Decimal("1")


def _funding_state(value, config):
    if value is None: return FundingState.UNKNOWN
    if value <= -config.funding_strong: return FundingState.STRONGLY_NEGATIVE
    if value < -config.funding_positive: return FundingState.NEGATIVE
    if value >= config.funding_strong: return FundingState.STRONGLY_POSITIVE
    if value > config.funding_positive: return FundingState.POSITIVE
    return FundingState.NEUTRAL


def _oi_state(value, config):
    if value is None: return OIState.UNKNOWN
    if value >= config.oi_rapid_change_15m: return OIState.RAPIDLY_RISING
    if value > config.oi_stable_change: return OIState.RISING
    if value < -config.oi_stable_change: return OIState.FALLING
    return OIState.STABLE


def _basis_state(value, config):
    if value is None: return BasisState.UNKNOWN
    if value < -config.basis_neutral_pct: return BasisState.DISCOUNT
    if value <= config.basis_neutral_pct: return BasisState.NEUTRAL
    if value >= config.basis_extreme_pct: return BasisState.EXTREME_PREMIUM
    return BasisState.PREMIUM


def _liquidation_state(long_value, short_value, imbalance, config):
    total = long_value + short_value
    if total == ZERO: return LiquidationState.UNKNOWN
    if total >= config.liquidation_stress_notional: return LiquidationState.STRESS
    if imbalance is not None and imbalance >= config.liquidation_imbalance: return LiquidationState.SHORT_DOMINATED
    if imbalance is not None and imbalance <= -config.liquidation_imbalance: return LiquidationState.LONG_DOMINATED
    return LiquidationState.BALANCED


def _stress(funding, oi60, basis, liquidation, config):
    if liquidation is LiquidationState.STRESS:
        return LeverageStressState.HIGH, ("LIQUIDATION_NOTIONAL_STRESS",)
    flags = []
    if oi60 is not None and abs(oi60) >= config.oi_stress_change_60m: flags.append("MATERIAL_OI_CHANGE_60M")
    if funding in {FundingState.STRONGLY_NEGATIVE, FundingState.STRONGLY_POSITIVE}: flags.append("EXTREME_FUNDING")
    if basis in {BasisState.EXTREME_PREMIUM, BasisState.DISCOUNT}: flags.append("EXTREME_BASIS")
    if len(flags) >= 2: return LeverageStressState.HIGH, tuple(flags)
    if flags: return LeverageStressState.ELEVATED, tuple(flags)
    if oi60 is None and funding is FundingState.UNKNOWN: return LeverageStressState.UNKNOWN, ("STRESS_INPUTS_INSUFFICIENT",)
    return LeverageStressState.NORMAL, ("NO_STRESS_CONDITION",)


def _market_state(funding, oi, oi60, basis, liquidation, config):
    if liquidation is LiquidationState.STRESS: return DerivativesMarketState.LIQUIDATION_STRESS, ("LIQUIDATION_STRESS",)
    if oi60 is not None and oi60 <= -config.oi_stress_change_60m: return DerivativesMarketState.DELEVERAGING, ("OI_FALLING_MATERIALLY",)
    if oi is OIState.RAPIDLY_RISING and funding is FundingState.STRONGLY_POSITIVE: return DerivativesMarketState.LONG_CROWDING, ("RAPID_OI_AND_POSITIVE_FUNDING",)
    if oi is OIState.RAPIDLY_RISING and funding is FundingState.STRONGLY_NEGATIVE: return DerivativesMarketState.SHORT_CROWDING, ("RAPID_OI_AND_NEGATIVE_FUNDING",)
    if oi is OIState.RAPIDLY_RISING: return DerivativesMarketState.LEVERAGE_BUILDUP, ("RAPID_OI_RISE",)
    if oi is OIState.UNKNOWN or funding is FundingState.UNKNOWN or basis is BasisState.UNKNOWN: return DerivativesMarketState.INSUFFICIENT_DATA, ("CORE_INPUTS_INSUFFICIENT",)
    return DerivativesMarketState.NORMAL, ("NO_DIRECTIONAL_LEVERAGE_INFERENCE",)


def _agreement(venues):
    left, right = venues[Venue.BINANCE.value], venues[Venue.BYBIT.value]
    funding = _enum_agreement(left.funding_state, right.funding_state, FundingState.UNKNOWN,
                              ({FundingState.NEGATIVE, FundingState.STRONGLY_NEGATIVE}, {FundingState.POSITIVE, FundingState.STRONGLY_POSITIVE}))
    oi = _enum_agreement(left.oi_state, right.oi_state, OIState.UNKNOWN,
                         ({OIState.FALLING}, {OIState.RISING, OIState.RAPIDLY_RISING}))
    basis = _enum_agreement(left.basis_state, right.basis_state, BasisState.UNKNOWN,
                            ({BasisState.DISCOUNT}, {BasisState.PREMIUM, BasisState.EXTREME_PREMIUM}))
    values = (funding, oi, basis)
    overall = AgreementState.CONFLICT if AgreementState.CONFLICT in values else AgreementState.INSUFFICIENT_DATA if all(x is AgreementState.INSUFFICIENT_DATA for x in values) else AgreementState.CONSISTENT if all(x is AgreementState.CONSISTENT for x in values) else AgreementState.MIXED
    disagreements = tuple(name for name, value in zip(("FUNDING", "OI_DIRECTION", "BASIS"), values) if value is AgreementState.CONFLICT)
    return ExchangeAgreement(overall=overall, funding_consensus=funding, oi_direction_consensus=oi, basis_consensus=basis, disagreements=disagreements)


def _enum_agreement(left, right, unknown, polarities):
    if left is unknown or right is unknown: return AgreementState.INSUFFICIENT_DATA
    if left is right: return AgreementState.CONSISTENT
    negative, positive = polarities
    if (left in negative and right in positive) or (right in negative and left in positive): return AgreementState.CONFLICT
    return AgreementState.MIXED


def _aggregate_state(venues, agreement):
    if any(item.market_state is DerivativesMarketState.LIQUIDATION_STRESS for item in venues): return DerivativesMarketState.LIQUIDATION_STRESS
    if agreement.overall is AgreementState.CONFLICT: return DerivativesMarketState.INSUFFICIENT_DATA
    states = [item.market_state for item in venues]
    return states[0] if len(set(states)) == 1 else DerivativesMarketState.INSUFFICIENT_DATA


def _expected(data_type, values, start, end):
    if data_type is DerivativesDataType.LIQUIDATION:
        return None, "event-driven public liquidation stream; no complete historical denominator"
    if data_type is DerivativesDataType.OPEN_INTEREST:
        times = [item.event_time for item in values]
        window_start = min(times, default=start)
        window_end = max(times, default=end)
        expected = int((window_end - window_start) / timedelta(minutes=5)) + 1
        return expected, "5-minute intervals inside the explicitly requested pilot window"
    times = sorted({item.event_time for item in values if isinstance(item, FundingObservation) and item.rate_kind is FundingRateKind.SETTLED})
    if len(times) < 2:
        return None, "instrument-specific funding interval could not be inferred"
    intervals = [(right - left).total_seconds() for left, right in zip(times, times[1:]) if right > left]
    if not intervals:
        return None, "instrument-specific funding interval could not be inferred"
    seconds = sorted(intervals)[len(intervals)//2]
    return int((max(times) - min(times)).total_seconds() // seconds) + 1, "settled events expected inside the returned bounded history from the median observed instrument funding interval"
