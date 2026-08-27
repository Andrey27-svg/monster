from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from monster.common.fingerprint import fingerprint
from monster.derivatives.models import (
    DerivativesDataType, FundingObservation, FundingRateKind,
    LiquidationObservation, LiquidationSide, OpenInterestObservation,
    OpenInterestUnit, PriceKind, PriceObservation, ProvenanceMode,
    seal_observation,
)
from monster.derivatives.normalization import instrument_identity
from monster.market.models import Symbol
from monster.universe.models import Venue


NOW = datetime(2026, 8, 18, 12, tzinfo=UTC)


def _common(venue, symbol, event, provenance, source):
    return dict(
        venue=venue, symbol=symbol,
        instrument_id=instrument_identity(venue, symbol).perpetual_instrument_id,
        event_time=event, exchange_time=event,
        observed_at=NOW, recorded_at=NOW, provenance=provenance,
        source=source, raw_fingerprint=fingerprint({"source": source, "event": event}),
    )


def funding(venue=Venue.BINANCE, symbol=Symbol.BTC_USDT, *, rate="0.0001",
            event=NOW, settled=False, provenance=None):
    return seal_observation(
        FundingObservation,
        **_common(
            venue, symbol, event,
            provenance or (ProvenanceMode.BACKFILLED if settled else ProvenanceMode.LIVE_OBSERVED),
            f"{venue.value}-funding-{event.isoformat()}-{rate}",
        ),
        funding_rate=Decimal(rate), funding_time=event,
        next_funding_time=(None if settled else event + timedelta(hours=8)),
        rate_kind=FundingRateKind.SETTLED if settled else FundingRateKind.CURRENT_INDICATIVE,
    )


def oi(venue=Venue.BINANCE, symbol=Symbol.BTC_USDT, *, value="1000",
       event=NOW, provenance=ProvenanceMode.BACKFILLED):
    unit = OpenInterestUnit.CONTRACTS if venue is Venue.BINANCE else OpenInterestUnit.BASE_ASSET
    return seal_observation(
        OpenInterestObservation,
        **_common(venue, symbol, event, provenance, f"{venue.value}-oi-{event.isoformat()}-{value}"),
        open_interest=Decimal(value), unit=unit,
        notional_value=None, notional_unit=None,
        sampling_interval=timedelta(minutes=5),
    )


def price(venue=Venue.BINANCE, symbol=Symbol.BTC_USDT, *, value="100",
          event=NOW, perpetual=False):
    identity = instrument_identity(venue, symbol)
    data_type = DerivativesDataType.PERPETUAL_PRICE if perpetual else DerivativesDataType.SPOT_PRICE
    return seal_observation(
        PriceObservation,
        data_type=data_type, venue=venue, symbol=symbol,
        instrument_id=(identity.perpetual_instrument_id if perpetual else identity.spot_instrument_id),
        event_time=event, exchange_time=event, observed_at=NOW, recorded_at=NOW,
        provenance=ProvenanceMode.LIVE_OBSERVED,
        source=f"{venue.value}-{'perp' if perpetual else 'spot'}-{event.isoformat()}",
        raw_fingerprint=fingerprint({"venue": venue, "value": value, "perp": perpetual}),
        price=Decimal(value), price_kind=PriceKind.MARK if perpetual else PriceKind.LAST,
    )


def liquidation(venue=Venue.BINANCE, symbol=Symbol.BTC_USDT, *, side=LiquidationSide.LONG,
                notional="1000", event=NOW):
    price_value = Decimal("100")
    quantity = Decimal(notional) / price_value
    return seal_observation(
        LiquidationObservation,
        **_common(venue, symbol, event, ProvenanceMode.LIVE_OBSERVED,
                  f"{venue.value}-liq-{side.value}-{event.isoformat()}"),
        liquidation_id=f"liq:{venue.value}:{side.value}:{event.isoformat()}",
        side=side, quantity=quantity, price=price_value,
        notional_estimate=Decimal(notional),
    )


def complete_evidence(venue=Venue.BINANCE, *, funding_rate="0.0001",
                      oi_current="1020", perp="100.1", spot="100"):
    values = [
        funding(venue, event=NOW - timedelta(hours=8 * index),
                rate=str(Decimal("0.00005") * index), settled=True)
        for index in range(6, 0, -1)
    ]
    values.append(funding(venue, rate=funding_rate))
    values.extend([
        oi(venue, event=NOW - timedelta(minutes=60), value="1000"),
        oi(venue, event=NOW - timedelta(minutes=15), value="1005"),
        oi(venue, event=NOW - timedelta(minutes=5), value="1010"),
        oi(venue, event=NOW, value=oi_current, provenance=ProvenanceMode.LIVE_OBSERVED),
        price(venue, value=spot), price(venue, value=perp, perpetual=True),
    ])
    return values
