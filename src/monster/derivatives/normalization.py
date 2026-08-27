from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from monster.common.fingerprint import fingerprint
from monster.derivatives.models import (
    DerivativesDataType,
    FundingObservation,
    FundingRateKind,
    InstrumentIdentity,
    LiquidationObservation,
    LiquidationSide,
    OpenInterestObservation,
    OpenInterestUnit,
    PriceKind,
    PriceObservation,
    ProvenanceMode,
    seal_observation,
)
from monster.market.models import Symbol
from monster.universe.models import Venue


def utc_ms(value: Any) -> datetime:
    return datetime.fromtimestamp(int(value) / 1000, tz=UTC)


def instrument_identity(venue: Venue, symbol: Symbol) -> InstrumentIdentity:
    base, quote = symbol.value.split("/")
    native = f"{base}{quote}"
    return InstrumentIdentity(
        asset_id=f"ASSET:{base}", canonical_symbol=symbol, venue=venue,
        spot_instrument_id=f"{venue.value}:SPOT:{native}",
        perpetual_instrument_id=f"{venue.value}:PERPETUAL:{native}",
        spot_venue_symbol=native, perpetual_venue_symbol=native,
        base_asset=base, quote_asset=quote,
    )


def _decimal(value: Any, *, positive: bool = False, nonnegative: bool = False) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("invalid derivatives numeric value") from exc
    if not result.is_finite():
        raise ValueError("non-finite derivatives numeric value")
    if positive and result <= 0:
        raise ValueError("derivatives value must be positive")
    if nonnegative and result < 0:
        raise ValueError("derivatives value must be nonnegative")
    return result


def _base(*, model, venue: Venue, symbol: Symbol, event_time: datetime,
          observed_at: datetime, source: str, raw: Any,
          provenance: ProvenanceMode, recorded_at: datetime | None = None,
          **values):
    identity = instrument_identity(venue, symbol)
    return seal_observation(
        model,
        venue=venue, symbol=symbol,
        instrument_id=identity.perpetual_instrument_id,
        event_time=event_time, exchange_time=values.pop("exchange_time", event_time),
        observed_at=observed_at, recorded_at=recorded_at or observed_at,
        provenance=provenance, source=source,
        raw_fingerprint=fingerprint(raw), **values,
    )


def normalize_binance_current_funding(row: Mapping[str, Any], *, symbol: Symbol,
                                      observed_at: datetime) -> FundingObservation:
    event = utc_ms(row["time"])
    return _base(
        model=FundingObservation, venue=Venue.BINANCE, symbol=symbol,
        event_time=event, observed_at=observed_at,
        source="binance_fapi_premium_index", raw=row,
        provenance=ProvenanceMode.LIVE_OBSERVED,
        funding_rate=_decimal(row["lastFundingRate"]), funding_time=event,
        next_funding_time=utc_ms(row["nextFundingTime"]),
        rate_kind=FundingRateKind.CURRENT_INDICATIVE,
    )


def normalize_binance_funding_history(rows: list[Mapping[str, Any]], *, symbol: Symbol,
                                      observed_at: datetime) -> tuple[FundingObservation, ...]:
    result = []
    for row in rows:
        event = utc_ms(row["fundingTime"])
        result.append(_base(
            model=FundingObservation, venue=Venue.BINANCE, symbol=symbol,
            event_time=event, observed_at=observed_at,
            source="binance_fapi_funding_history", raw=row,
            provenance=ProvenanceMode.BACKFILLED,
            funding_rate=_decimal(row["fundingRate"]), funding_time=event,
            next_funding_time=None, rate_kind=FundingRateKind.SETTLED,
        ))
    return tuple(sorted(result, key=lambda item: item.event_time))


def normalize_bybit_current_funding(row: Mapping[str, Any], *, symbol: Symbol,
                                    exchange_time: datetime,
                                    observed_at: datetime) -> FundingObservation:
    return _base(
        model=FundingObservation, venue=Venue.BYBIT, symbol=symbol,
        event_time=exchange_time, observed_at=observed_at,
        source="bybit_v5_linear_ticker", raw=row,
        provenance=ProvenanceMode.LIVE_OBSERVED,
        funding_rate=_decimal(row["fundingRate"]), funding_time=exchange_time,
        next_funding_time=utc_ms(row["nextFundingTime"]),
        rate_kind=FundingRateKind.CURRENT_INDICATIVE,
    )


def normalize_bybit_funding_history(payload: Mapping[str, Any], *, symbol: Symbol,
                                    observed_at: datetime) -> tuple[FundingObservation, ...]:
    if int(payload.get("retCode", -1)) != 0:
        raise ValueError("Bybit funding response failed")
    rows = payload.get("result", {}).get("list")
    if not isinstance(rows, list):
        raise ValueError("Bybit funding list missing")
    result = []
    for row in rows:
        event = utc_ms(row["fundingRateTimestamp"])
        result.append(_base(
            model=FundingObservation, venue=Venue.BYBIT, symbol=symbol,
            event_time=event, observed_at=observed_at,
            source="bybit_v5_funding_history", raw=row,
            provenance=ProvenanceMode.BACKFILLED,
            funding_rate=_decimal(row["fundingRate"]), funding_time=event,
            next_funding_time=None, rate_kind=FundingRateKind.SETTLED,
        ))
    return tuple(sorted(result, key=lambda item: item.event_time))


def normalize_binance_oi_history(rows: list[Mapping[str, Any]], *, symbol: Symbol,
                                 observed_at: datetime) -> tuple[OpenInterestObservation, ...]:
    result = []
    for row in rows:
        event = utc_ms(row["timestamp"])
        result.append(_base(
            model=OpenInterestObservation, venue=Venue.BINANCE, symbol=symbol,
            event_time=event, observed_at=observed_at,
            source="binance_futures_open_interest_hist", raw=row,
            provenance=ProvenanceMode.BACKFILLED,
            open_interest=_decimal(row["sumOpenInterest"], nonnegative=True),
            unit=OpenInterestUnit.CONTRACTS,
            notional_value=_decimal(row["sumOpenInterestValue"], nonnegative=True),
            notional_unit=OpenInterestUnit.QUOTE_NOTIONAL,
            sampling_interval=timedelta(minutes=5),
        ))
    return tuple(sorted(result, key=lambda item: item.event_time))


def normalize_binance_current_oi(row: Mapping[str, Any], *, symbol: Symbol,
                                 observed_at: datetime) -> OpenInterestObservation:
    event = utc_ms(row["time"])
    return _base(
        model=OpenInterestObservation, venue=Venue.BINANCE, symbol=symbol,
        event_time=event, observed_at=observed_at,
        source="binance_fapi_open_interest", raw=row,
        provenance=ProvenanceMode.LIVE_OBSERVED,
        open_interest=_decimal(row["openInterest"], nonnegative=True),
        unit=OpenInterestUnit.CONTRACTS,
        notional_value=None, notional_unit=None, sampling_interval=None,
    )


def normalize_bybit_oi_history(payload: Mapping[str, Any], *, symbol: Symbol,
                               observed_at: datetime) -> tuple[OpenInterestObservation, ...]:
    if int(payload.get("retCode", -1)) != 0:
        raise ValueError("Bybit OI response failed")
    rows = payload.get("result", {}).get("list")
    if not isinstance(rows, list):
        raise ValueError("Bybit OI list missing")
    result = []
    for row in rows:
        event = utc_ms(row["timestamp"])
        result.append(_base(
            model=OpenInterestObservation, venue=Venue.BYBIT, symbol=symbol,
            event_time=event, observed_at=observed_at,
            source="bybit_v5_open_interest", raw=row,
            provenance=ProvenanceMode.BACKFILLED,
            open_interest=_decimal(row["openInterest"], nonnegative=True),
            unit=OpenInterestUnit.BASE_ASSET,
            notional_value=None, notional_unit=None,
            sampling_interval=timedelta(minutes=5),
        ))
    return tuple(sorted(result, key=lambda item: item.event_time))


def normalize_bybit_current_oi(row: Mapping[str, Any], *, symbol: Symbol,
                               exchange_time: datetime,
                               observed_at: datetime) -> OpenInterestObservation:
    return _base(
        model=OpenInterestObservation, venue=Venue.BYBIT, symbol=symbol,
        event_time=exchange_time, observed_at=observed_at,
        source="bybit_v5_linear_ticker", raw=row,
        provenance=ProvenanceMode.LIVE_OBSERVED,
        open_interest=_decimal(row["openInterest"], nonnegative=True),
        unit=OpenInterestUnit.BASE_ASSET,
        notional_value=_decimal(row["openInterestValue"], nonnegative=True),
        notional_unit=OpenInterestUnit.QUOTE_NOTIONAL,
        sampling_interval=None,
    )


def normalize_price(*, venue: Venue, symbol: Symbol, market_type: DerivativesDataType,
                    price: Any, price_kind: PriceKind, event_time: datetime,
                    observed_at: datetime, source: str, raw: Any) -> PriceObservation:
    identity = instrument_identity(venue, symbol)
    instrument_id = (
        identity.spot_instrument_id
        if market_type is DerivativesDataType.SPOT_PRICE
        else identity.perpetual_instrument_id
    )
    return seal_observation(
        PriceObservation,
        data_type=market_type, venue=venue, symbol=symbol,
        instrument_id=instrument_id, event_time=event_time,
        exchange_time=event_time, observed_at=observed_at, recorded_at=observed_at,
        provenance=ProvenanceMode.LIVE_OBSERVED, source=source,
        raw_fingerprint=fingerprint(raw), price=_decimal(price, positive=True),
        price_kind=price_kind,
    )


def normalize_binance_liquidation(message: Mapping[str, Any], *,
                                  observed_at: datetime) -> LiquidationObservation:
    order = message.get("o")
    if not isinstance(order, Mapping):
        raise ValueError("Binance liquidation order missing")
    symbol = Symbol(f"{str(order['s'])[:-4]}/USDT")
    event = utc_ms(order.get("T", message["E"]))
    side = LiquidationSide.LONG if str(order["S"]).upper() == "SELL" else LiquidationSide.SHORT
    price = _decimal(order.get("ap") or order.get("p"), positive=True)
    quantity = _decimal(order.get("z") or order.get("q"), positive=True)
    return _base(
        model=LiquidationObservation, venue=Venue.BINANCE, symbol=symbol,
        event_time=event, observed_at=observed_at,
        source="binance_force_order_ws", raw=message,
        provenance=ProvenanceMode.LIVE_OBSERVED,
        liquidation_id=f"{order['s']}:{order.get('T', message['E'])}:{order.get('z', order.get('q'))}",
        side=side, quantity=quantity, price=price,
        notional_estimate=quantity * price,
    )


def normalize_bybit_liquidations(message: Mapping[str, Any], *,
                                 observed_at: datetime) -> tuple[LiquidationObservation, ...]:
    rows = message.get("data")
    if not isinstance(rows, list):
        raise ValueError("Bybit liquidation list missing")
    result = []
    for row in rows:
        native = str(row["s"])
        symbol = Symbol(f"{native[:-4]}/USDT")
        event = utc_ms(row["T"])
        side = LiquidationSide.LONG if str(row["S"]).upper() == "BUY" else LiquidationSide.SHORT
        price = _decimal(row["p"], positive=True)
        quantity = _decimal(row["v"], positive=True)
        result.append(_base(
            model=LiquidationObservation, venue=Venue.BYBIT, symbol=symbol,
            event_time=event, observed_at=observed_at,
            source="bybit_all_liquidation_ws", raw=row,
            provenance=ProvenanceMode.LIVE_OBSERVED,
            liquidation_id=f"{native}:{row['T']}:{row['S']}:{row['v']}:{row['p']}",
            side=side, quantity=quantity, price=price,
            notional_estimate=quantity * price,
        ))
    return tuple(result)
