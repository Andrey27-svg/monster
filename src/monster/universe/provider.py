from __future__ import annotations

from datetime import UTC, datetime
from typing import Callable, Protocol

import httpx

from monster.universe.models import (
    EvidenceQuality,
    HistoricalCoverage,
    LifecycleStatus,
    MarketType,
    ProviderInstrument,
    ProviderSnapshot,
    ProvenanceMode,
    Venue,
)


class UniverseMetadataProvider(Protocol):
    venue: Venue
    async def fetch_current(self) -> ProviderSnapshot: ...


def _now() -> datetime:
    return datetime.now(UTC)


class _PublicSpotProvider:
    venue: Venue
    provider_name: str
    url: str

    def __init__(self, *, timeout_seconds: float = 10.0,
                 transport: httpx.AsyncBaseTransport | None = None,
                 clock: Callable[[], datetime] = _now) -> None:
        self.timeout_seconds = timeout_seconds
        self.transport = transport
        self.clock = clock

    async def _get(self, params: dict[str, str] | None = None) -> dict:
        async with httpx.AsyncClient(timeout=self.timeout_seconds,
                                     follow_redirects=False, trust_env=False,
                                     transport=self.transport) as client:
            response = await client.get(self.url, params=params)
            response.raise_for_status()
            return response.json()

    async def fetch_current(self) -> ProviderSnapshot:
        observed_at = self.clock().astimezone(UTC)
        try:
            payload = await self._fetch_payload()
            instruments = tuple(self._parse(payload, observed_at))
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            return ProviderSnapshot(
                provider=self.provider_name, venue=self.venue,
                market_type=MarketType.SPOT, observed_at=observed_at,
                coverage=HistoricalCoverage.UNAVAILABLE,
                warnings=(f"PROVIDER_UNAVAILABLE:{type(exc).__name__}",),
                request_count=1,
            )
        return ProviderSnapshot(
            provider=self.provider_name, venue=self.venue,
            market_type=MarketType.SPOT, observed_at=observed_at,
            instruments=instruments, coverage=HistoricalCoverage.PARTIAL,
            warnings=("CURRENT_METADATA_ONLY",
                      "HISTORICAL_LISTING_AND_DELISTING_COVERAGE_NOT_PROVEN"),
            request_count=1,
        )

    async def _fetch_payload(self) -> dict:
        return await self._get()

    def _parse(self, payload: dict, observed_at: datetime):
        raise NotImplementedError


class BinanceSpotUniverseProvider(_PublicSpotProvider):
    venue = Venue.BINANCE
    provider_name = "binance-public-exchange-info-v3"
    url = "https://data-api.binance.vision/api/v3/exchangeInfo"
    _statuses = {
        "PRE_TRADING": LifecycleStatus.ANNOUNCED,
        "TRADING": LifecycleStatus.TRADING,
        "BREAK": LifecycleStatus.SUSPENDED,
        "HALT": LifecycleStatus.SUSPENDED,
    }

    def _parse(self, payload: dict, observed_at: datetime):
        for row in payload.get("symbols", ()):
            if not row.get("isSpotTradingAllowed", False):
                continue
            base = str(row["baseAsset"]).upper()
            quote = str(row["quoteAsset"]).upper()
            venue_symbol = str(row["symbol"]).upper()
            raw_status = str(row.get("status", "UNKNOWN")).upper()
            filters = {
                str(item.get("filterType")): item
                for item in row.get("filters", ())
                if isinstance(item, dict) and item.get("filterType")
            }
            lot = filters.get("LOT_SIZE", {})
            notional = filters.get("NOTIONAL", filters.get("MIN_NOTIONAL", {}))
            price = filters.get("PRICE_FILTER", {})
            yield ProviderInstrument(
                source_asset_id=f"BINANCE:{base}",
                source_instrument_id=f"BINANCE:{venue_symbol}",
                venue=self.venue, market_type=MarketType.SPOT,
                venue_symbol=venue_symbol, base_asset=base, quote_asset=quote,
                status=self._statuses.get(raw_status, LifecycleStatus.UNKNOWN),
                effective_at=observed_at, observed_at=observed_at,
                quality=EvidenceQuality.PARTIAL, source=self.provider_name,
                provenance_mode=ProvenanceMode.LIVE_OBSERVED,
                detail={
                    "exchange_status": raw_status,
                    "base_asset_precision": row.get("baseAssetPrecision"),
                    "quantity_step": lot.get("stepSize"),
                    "min_quantity": lot.get("minQty"),
                    "max_quantity": lot.get("maxQty"),
                    "price_tick": price.get("tickSize"),
                    "min_notional": notional.get("minNotional"),
                    "metadata_kind": "CURRENT_PUBLIC_EXCHANGE_INFO",
                },
            )


class BybitSpotUniverseProvider(_PublicSpotProvider):
    venue = Venue.BYBIT
    provider_name = "bybit-public-instruments-info-v5"
    url = "https://api.bybit.com/v5/market/instruments-info"

    async def _fetch_payload(self) -> dict:
        return await self._get({"category": "spot"})

    def _parse(self, payload: dict, observed_at: datetime):
        for row in payload.get("result", {}).get("list", ()):
            base = str(row["baseCoin"]).upper()
            quote = str(row["quoteCoin"]).upper()
            venue_symbol = str(row["symbol"]).upper()
            raw_status = str(row.get("status", "UNKNOWN"))
            status = LifecycleStatus.TRADING if raw_status.lower() == "trading" else LifecycleStatus.UNKNOWN
            source_id = str(row.get("symbolId") or venue_symbol)
            yield ProviderInstrument(
                source_asset_id=f"BYBIT:{base}",
                source_instrument_id=f"BYBIT:{source_id}",
                venue=self.venue, market_type=MarketType.SPOT,
                venue_symbol=venue_symbol, base_asset=base, quote_asset=quote,
                status=status, effective_at=observed_at, observed_at=observed_at,
                quality=EvidenceQuality.PARTIAL, source=self.provider_name,
                provenance_mode=ProvenanceMode.LIVE_OBSERVED,
                detail={"exchange_status": raw_status},
            )
