from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from monster.derivatives.models import (
    FundingObservation, FundingRateKind, LiquidationSide, OpenInterestUnit,
    ProvenanceMode,
)
from monster.derivatives.normalization import (
    instrument_identity, normalize_binance_current_funding,
    normalize_binance_funding_history, normalize_binance_liquidation,
    normalize_binance_oi_history, normalize_bybit_current_funding,
    normalize_bybit_funding_history, normalize_bybit_liquidations,
    normalize_bybit_oi_history,
)
from monster.market.models import Symbol
from monster.universe.models import Venue
from tests.derivatives.helpers import NOW, funding


def test_funding_normalization_binance():
    value = normalize_binance_current_funding({
        "symbol": "BTCUSDT", "lastFundingRate": "0.0001",
        "nextFundingTime": int((NOW + timedelta(hours=8)).timestamp() * 1000),
        "time": int(NOW.timestamp() * 1000), "markPrice": "100",
    }, symbol=Symbol.BTC_USDT, observed_at=NOW)
    assert value.funding_rate == Decimal("0.0001")
    assert value.rate_kind is FundingRateKind.CURRENT_INDICATIVE
    assert value.provenance is ProvenanceMode.LIVE_OBSERVED


def test_funding_normalization_bybit():
    value = normalize_bybit_current_funding({
        "fundingRate": "-0.0002",
        "nextFundingTime": str(int((NOW + timedelta(hours=8)).timestamp() * 1000)),
    }, symbol=Symbol.ETH_USDT, exchange_time=NOW, observed_at=NOW)
    assert value.funding_rate == Decimal("-0.0002")
    assert value.venue is Venue.BYBIT


def test_funding_history_is_backfilled_and_sorted_for_both_venues():
    times = [NOW - timedelta(hours=8), NOW - timedelta(hours=16)]
    binance = normalize_binance_funding_history([
        {"fundingRate": "0.1", "fundingTime": int(item.timestamp() * 1000)} for item in times
    ], symbol=Symbol.BTC_USDT, observed_at=NOW)
    bybit = normalize_bybit_funding_history({"retCode": 0, "result": {"list": [
        {"fundingRate": "0.1", "fundingRateTimestamp": str(int(item.timestamp() * 1000))} for item in times
    ]}}, symbol=Symbol.BTC_USDT, observed_at=NOW)
    assert all(item.provenance is ProvenanceMode.BACKFILLED for item in (*binance, *bybit))
    assert binance[0].event_time < binance[1].event_time


def test_oi_normalization_binance_has_explicit_contract_and_notional_units():
    value = normalize_binance_oi_history([{
        "sumOpenInterest": "123", "sumOpenInterestValue": "456",
        "timestamp": int(NOW.timestamp() * 1000),
    }], symbol=Symbol.BTC_USDT, observed_at=NOW)[0]
    assert value.unit is OpenInterestUnit.CONTRACTS
    assert value.notional_unit is OpenInterestUnit.QUOTE_NOTIONAL


def test_oi_normalization_bybit_linear_is_base_asset_unit():
    payload = {"retCode": 0, "result": {"list": [{
        "openInterest": "12.3", "timestamp": str(int(NOW.timestamp() * 1000)),
    }]}}
    value = normalize_bybit_oi_history(payload, symbol=Symbol.ETH_USDT, observed_at=NOW)[0]
    assert value.unit is OpenInterestUnit.BASE_ASSET
    assert value.notional_value is None


def test_invalid_negative_oi_fails_closed():
    with pytest.raises((ValueError, ValidationError)):
        normalize_binance_oi_history([{
            "sumOpenInterest": "-1", "sumOpenInterestValue": "2",
            "timestamp": int(NOW.timestamp() * 1000),
        }], symbol=Symbol.BTC_USDT, observed_at=NOW)


def test_liquidation_parsing_and_side_semantics():
    binance = normalize_binance_liquidation({"E": int(NOW.timestamp()*1000), "o": {
        "s": "BTCUSDT", "S": "SELL", "T": int(NOW.timestamp()*1000),
        "ap": "100", "z": "2",
    }}, observed_at=NOW)
    bybit = normalize_bybit_liquidations({"data": [{
        "s": "ETHUSDT", "S": "Buy", "T": int(NOW.timestamp()*1000),
        "p": "2000", "v": "1",
    }]}, observed_at=NOW)[0]
    assert binance.side is bybit.side is LiquidationSide.LONG
    assert binance.notional_estimate == Decimal("200")


def test_spot_and_perpetual_identity_are_not_the_same_object():
    value = instrument_identity(Venue.BINANCE, Symbol.SOL_USDT)
    assert value.spot_instrument_id != value.perpetual_instrument_id
    assert value.asset_id == "ASSET:SOL"


def test_observation_is_immutable_and_fingerprint_detects_mutation():
    value = funding()
    with pytest.raises(ValidationError):
        value.funding_rate = Decimal("1")
    with pytest.raises(ValidationError, match="fingerprint"):
        FundingObservation.model_validate({
            **value.model_dump(mode="python"), "funding_rate": Decimal("1")
        })
