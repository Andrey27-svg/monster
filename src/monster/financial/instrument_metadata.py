"""Versioned public Binance Spot quantity metadata used by financial policy.

The registry is a deterministic snapshot of Binance ``exchangeInfo`` observed
on 2026-08-21.  It is not fetched implicitly during startup.  The existing
universe provider uses the same public endpoint and now preserves these fields
for future point-in-time observations.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from monster.market.models import Symbol


METADATA_VERSION = "binance-spot-exchange-info-2026-08-21-v1"
METADATA_SOURCE = "https://data-api.binance.vision/api/v3/exchangeInfo"
METADATA_OBSERVED_AT = datetime(2026, 8, 21, tzinfo=UTC)


@dataclass(frozen=True)
class InstrumentQuantityMetadata:
    symbol: Symbol
    venue: str
    market_type: str
    quantity_step: Decimal
    min_quantity: Decimal
    min_notional_quote: Decimal
    base_precision: int
    source: str = METADATA_SOURCE
    observed_at: datetime = METADATA_OBSERVED_AT
    version: str = METADATA_VERSION


def _metadata(symbol: Symbol, step: str, minimum: str, min_notional: str) -> InstrumentQuantityMetadata:
    return InstrumentQuantityMetadata(
        symbol=symbol,
        venue="BINANCE",
        market_type="SPOT",
        quantity_step=Decimal(step),
        min_quantity=Decimal(minimum),
        min_notional_quote=Decimal(min_notional),
        base_precision=8,
    )


BINANCE_SPOT_QUANTITY_METADATA = {
    Symbol.ADA_USDT: _metadata(Symbol.ADA_USDT, "0.1", "0.1", "5"),
    Symbol.AVAX_USDT: _metadata(Symbol.AVAX_USDT, "0.01", "0.01", "5"),
    Symbol.BCH_USDT: _metadata(Symbol.BCH_USDT, "0.001", "0.001", "5"),
    Symbol.BNB_USDT: _metadata(Symbol.BNB_USDT, "0.001", "0.001", "5"),
    Symbol.BTC_USDT: _metadata(Symbol.BTC_USDT, "0.00001", "0.00001", "5"),
    Symbol.DOGE_USDT: _metadata(Symbol.DOGE_USDT, "1", "1", "1"),
    Symbol.DOT_USDT: _metadata(Symbol.DOT_USDT, "0.01", "0.01", "5"),
    Symbol.ETH_USDT: _metadata(Symbol.ETH_USDT, "0.0001", "0.0001", "5"),
    Symbol.LINK_USDT: _metadata(Symbol.LINK_USDT, "0.01", "0.01", "5"),
    Symbol.LTC_USDT: _metadata(Symbol.LTC_USDT, "0.001", "0.001", "5"),
    Symbol.SOL_USDT: _metadata(Symbol.SOL_USDT, "0.001", "0.001", "5"),
    Symbol.XRP_USDT: _metadata(Symbol.XRP_USDT, "0.1", "0.1", "5"),
}


def metadata_for(symbol: Symbol | str) -> InstrumentQuantityMetadata | None:
    try:
        key = symbol if isinstance(symbol, Symbol) else Symbol(symbol)
    except ValueError:
        return None
    return BINANCE_SPOT_QUANTITY_METADATA.get(key)
