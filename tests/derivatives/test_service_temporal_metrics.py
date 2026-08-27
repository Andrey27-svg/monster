from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from monster.derivatives.models import (
    AgreementState, BasisState, CoverageClass, DerivativesDataType,
    DerivativesMarketState, FundingObservation, FundingState,
    LeverageStressState, LiquidationSide, OIState, ProvenanceMode,
)
from monster.derivatives.service import DerivativesService
from monster.market.models import Symbol
from monster.universe.models import Venue
from tests.derivatives.helpers import NOW, complete_evidence, funding, liquidation, oi, price


def ready_service(**kwargs):
    service = DerivativesService()
    for venue in Venue:
        service.ingest_many(complete_evidence(venue, **kwargs))
    return service


def test_basis_calculation_and_states():
    value = ready_service(perp="100.1", spot="100").snapshot(Symbol.BTC_USDT, as_of=NOW)
    binance = value.venues["BINANCE"]
    assert binance.basis_abs == Decimal("0.1")
    assert binance.basis_pct == Decimal("0.1")
    assert binance.basis_state is BasisState.PREMIUM


def test_basis_timestamp_skew_rejected():
    service = DerivativesService()
    service.ingest_many([
        price(event=NOW - timedelta(seconds=30)),
        price(event=NOW, perpetual=True), funding(), oi(event=NOW),
    ])
    value = service.snapshot(Symbol.BTC_USDT, as_of=NOW).venues["BINANCE"]
    assert value.basis_pct is None
    assert "BASIS_TIMESTAMP_SKEW_EXCEEDED" in value.quality_warnings


def test_stale_observation_is_explicit():
    service = ready_service()
    value = service.snapshot(Symbol.BTC_USDT, as_of=NOW + timedelta(minutes=11))
    assert "VENUE_DATA_STALE" in value.venues["BINANCE"].quality_warnings


def test_duplicate_observation_counted_and_not_reinserted():
    service = DerivativesService(); value = funding()
    assert service.ingest(value) is True
    assert service.ingest(value) is False
    assert service.duplicates == 1 and len(service.observations) == 1


def test_out_of_order_event_rejected():
    service = DerivativesService()
    assert service.ingest(oi(event=NOW)) is True
    assert service.ingest(oi(event=NOW - timedelta(minutes=5), value="900")) is False
    assert service.out_of_order == 1


def test_future_evidence_rejected_by_observation_contract():
    with pytest.raises(ValidationError, match="future"):
        funding(event=NOW + timedelta(seconds=1))


def test_future_observed_evidence_not_visible_and_boundary_is_inclusive():
    service = DerivativesService(); value = funding()
    service.ingest(value)
    before = service.snapshot(Symbol.BTC_USDT, as_of=NOW - timedelta(microseconds=1))
    boundary = service.snapshot(Symbol.BTC_USDT, as_of=NOW)
    assert before.venues["BINANCE"].funding_state is FundingState.UNKNOWN
    assert boundary.venues["BINANCE"].funding_rate == value.funding_rate


def test_backfilled_provenance_remains_visible_not_live():
    service = DerivativesService(); service.ingest(funding(settled=True, event=NOW-timedelta(hours=8)))
    value = service.snapshot(Symbol.BTC_USDT, as_of=NOW)
    assert value.venues["BINANCE"].provenance == (ProvenanceMode.BACKFILLED,)


def test_deterministic_derived_metrics_and_snapshot_fingerprint():
    left = ready_service().snapshot(Symbol.BTC_USDT, as_of=NOW)
    right = ready_service().snapshot(Symbol.BTC_USDT, as_of=NOW)
    assert left == right
    assert left.snapshot_fingerprint == right.snapshot_fingerprint
    venue = left.venues["BINANCE"]
    assert venue.oi_change_5m == Decimal("1020") / Decimal("1010") - 1
    assert venue.oi_change_60m == Decimal("0.02")
    assert venue.funding_zscore is not None


def test_cross_exchange_consensus():
    value = ready_service().snapshot(Symbol.BTC_USDT, as_of=NOW)
    assert value.agreement.funding_consensus is AgreementState.CONSISTENT
    assert value.agreement.overall in {AgreementState.CONSISTENT, AgreementState.MIXED}


def test_cross_exchange_funding_conflict_is_not_averaged():
    service = DerivativesService()
    service.ingest_many(complete_evidence(Venue.BINANCE, funding_rate="0.001"))
    service.ingest_many(complete_evidence(Venue.BYBIT, funding_rate="-0.001"))
    value = service.snapshot(Symbol.BTC_USDT, as_of=NOW)
    assert value.agreement.funding_consensus is AgreementState.CONFLICT
    assert value.market_state is DerivativesMarketState.INSUFFICIENT_DATA


def test_insufficient_data_is_explicit():
    value = DerivativesService().snapshot(Symbol.BTC_USDT, as_of=NOW)
    assert value.market_state is DerivativesMarketState.INSUFFICIENT_DATA
    assert value.coverage is CoverageClass.UNAVAILABLE


def test_liquidation_metrics_and_stress_are_explainable():
    service = ready_service()
    service.ingest(liquidation(side=LiquidationSide.LONG, notional="120000"))
    value = service.snapshot(Symbol.BTC_USDT, as_of=NOW).venues["BINANCE"]
    assert value.liquidation_long_notional == Decimal("120000")
    assert value.leverage_stress is LeverageStressState.HIGH
    assert value.market_state is DerivativesMarketState.LIQUIDATION_STRESS
    assert "LIQUIDATION_NOTIONAL_STRESS" in value.reason_codes


def test_oi_state_uses_direction_not_bullish_label():
    value = ready_service(oi_current="1100").snapshot(Symbol.BTC_USDT, as_of=NOW)
    assert value.venues["BINANCE"].oi_state is OIState.RAPIDLY_RISING
    assert "BUY" not in " ".join(value.venues["BINANCE"].reason_codes)


def test_coverage_denominators_are_data_type_specific():
    service = ready_service()
    values = service.coverage(
        start=NOW-timedelta(days=3), end=NOW, symbols=(Symbol.BTC_USDT,)
    )
    oi_metric = next(item for item in values if item.venue is Venue.BINANCE and item.data_type is DerivativesDataType.OPEN_INTEREST)
    liquidation_metric = next(item for item in values if item.venue is Venue.BINANCE and item.data_type is DerivativesDataType.LIQUIDATION)
    assert oi_metric.expected_observations == 13
    assert liquidation_metric.expected_observations is None
    assert "event-driven" in liquidation_metric.denominator
