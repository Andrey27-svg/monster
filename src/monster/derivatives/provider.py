from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Callable

import httpx

from monster.derivatives.models import AnyObservation, DerivativesConfig, DerivativesDataType, PriceKind
from monster.derivatives.normalization import (
    normalize_binance_current_funding,
    normalize_binance_current_oi,
    normalize_binance_funding_history,
    normalize_binance_oi_history,
    normalize_bybit_current_funding,
    normalize_bybit_current_oi,
    normalize_bybit_funding_history,
    normalize_bybit_oi_history,
    normalize_price,
    utc_ms,
)
from monster.market.models import Symbol
from monster.universe.models import Venue


BINANCE_FAPI = "https://fapi.binance.com"
BINANCE_SPOT_PUBLIC = "https://data-api.binance.vision"
BYBIT_PUBLIC = "https://api.bybit.com"


@dataclass(frozen=True)
class ProviderCollection:
    observations: tuple[AnyObservation, ...]
    errors: tuple[str, ...]
    request_count: int
    capabilities: dict[str, dict[str, str]]


class PublicDerivativesProvider:
    """Unsigned GET-only client with a bounded request and concurrency budget."""

    def __init__(self, config: DerivativesConfig | None = None, *,
                 transport: httpx.AsyncBaseTransport | None = None,
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC),
                 timeout_seconds: float = 10.0) -> None:
        self.config = config or DerivativesConfig()
        self.transport = transport
        self.clock = clock
        self.timeout_seconds = timeout_seconds
        self.request_count = 0
        self._semaphore = asyncio.Semaphore(self.config.max_concurrency)

    async def collect(self, symbols: tuple[Symbol, ...]) -> ProviderCollection:
        observations: list[AnyObservation] = []
        errors: list[str] = []
        async with httpx.AsyncClient(
            timeout=self.timeout_seconds, follow_redirects=False,
            trust_env=False, transport=self.transport,
            headers={"User-Agent": "Monster-Derivatives-Research/1.0"},
        ) as client:
            bulk = await asyncio.gather(
                self._safe(client, BINANCE_FAPI + "/fapi/v1/premiumIndex", None, "BINANCE_PREMIUM", errors),
                self._safe(client, BINANCE_SPOT_PUBLIC + "/api/v3/ticker/price", None, "BINANCE_SPOT", errors),
                self._safe(client, BYBIT_PUBLIC + "/v5/market/tickers", {"category": "linear"}, "BYBIT_LINEAR", errors),
                self._safe(client, BYBIT_PUBLIC + "/v5/market/tickers", {"category": "spot"}, "BYBIT_SPOT", errors),
            )
            self._parse_bulk(bulk, symbols, observations, errors)
            tasks = []
            for symbol in symbols:
                native = symbol.value.replace("/", "")
                tasks.extend((
                    self._history(client, Venue.BINANCE, "FUNDING", symbol,
                                  BINANCE_FAPI + "/fapi/v1/fundingRate",
                                  {"symbol": native, "limit": "30"}, errors),
                    self._history(client, Venue.BINANCE, "OI", symbol,
                                  BINANCE_FAPI + "/futures/data/openInterestHist",
                                  {"symbol": native, "period": "5m", "limit": "13"}, errors),
                    self._history(client, Venue.BINANCE, "OI_CURRENT", symbol,
                                  BINANCE_FAPI + "/fapi/v1/openInterest",
                                  {"symbol": native}, errors),
                    self._history(client, Venue.BYBIT, "FUNDING", symbol,
                                  BYBIT_PUBLIC + "/v5/market/funding/history",
                                  {"category": "linear", "symbol": native, "limit": "30"}, errors),
                    self._history(client, Venue.BYBIT, "OI", symbol,
                                  BYBIT_PUBLIC + "/v5/market/open-interest",
                                  {"category": "linear", "symbol": native,
                                   "intervalTime": "5min", "limit": "13"}, errors),
                ))
            for values in await asyncio.gather(*tasks):
                observations.extend(values)
        capabilities = {
            venue.value: {
                "funding": "AVAILABLE_PUBLIC_REST",
                "open_interest": "AVAILABLE_PUBLIC_REST_5M",
                "basis": "AVAILABLE_RECONSTRUCTED_FROM_PUBLIC_PRICES",
                "liquidations": "PARTIAL_PUBLIC_WEBSOCKET_LIVE_ONLY_NO_REST_HISTORY",
                "trading": "FORBIDDEN_NOT_IMPLEMENTED",
            }
            for venue in Venue
        }
        return ProviderCollection(
            observations=tuple(observations), errors=tuple(sorted(set(errors))),
            request_count=self.request_count, capabilities=capabilities,
        )

    async def collect_current(self, symbols: tuple[Symbol, ...]) -> ProviderCollection:
        """Bounded recurring sample: four bulk GETs plus one Binance OI GET/symbol.

        Historical funding/OI endpoints intentionally remain exclusive to the
        explicit bounded pilot/backfill path in ``collect``.
        """
        self.request_count = 0
        observations: list[AnyObservation] = []
        errors: list[str] = []
        async with httpx.AsyncClient(
            timeout=self.timeout_seconds, follow_redirects=False, trust_env=False,
            transport=self.transport,
            headers={"User-Agent": "Monster-Continuous-Research/1.0"},
        ) as client:
            bulk = await asyncio.gather(
                self._safe(client, BINANCE_FAPI + "/fapi/v1/premiumIndex", None, "BINANCE_PREMIUM", errors),
                self._safe(client, BINANCE_SPOT_PUBLIC + "/api/v3/ticker/price", None, "BINANCE_SPOT", errors),
                self._safe(client, BYBIT_PUBLIC + "/v5/market/tickers", {"category": "linear"}, "BYBIT_LINEAR", errors),
                self._safe(client, BYBIT_PUBLIC + "/v5/market/tickers", {"category": "spot"}, "BYBIT_SPOT", errors),
            )
            self._parse_bulk(bulk, symbols, observations, errors)
            current_oi = await asyncio.gather(*(
                self._history(client, Venue.BINANCE, "OI_CURRENT", symbol,
                    BINANCE_FAPI + "/fapi/v1/openInterest",
                    {"symbol": symbol.value.replace("/", "")}, errors)
                for symbol in symbols
            ))
            for values in current_oi:
                observations.extend(values)
        capabilities = {venue.value: {
            "funding": "CURRENT_PUBLIC_REST", "open_interest": "CURRENT_PUBLIC_REST",
            "basis": "CURRENT_PUBLIC_PRICES", "liquidations": "UNAVAILABLE_NO_NEW_STREAM",
            "trading": "FORBIDDEN_NOT_IMPLEMENTED",
        } for venue in Venue}
        return ProviderCollection(tuple(observations), tuple(sorted(set(errors))),
                                  self.request_count, capabilities)

    async def _safe(self, client, url, params, label, errors):
        try:
            return await self._get(client, url, params)
        except (httpx.HTTPError, ValueError, RuntimeError) as exc:
            errors.append(f"{label}:{type(exc).__name__}:{str(exc)[:160]}")
            return None

    async def _get(self, client, url, params):
        last_error = None
        for attempt in range(2):
            async with self._semaphore:
                if self.request_count >= self.config.max_requests:
                    raise RuntimeError("public derivatives request budget exhausted")
                self.request_count += 1
                response = await client.get(url, params=params)
                if response.status_code == 429 or response.status_code >= 500:
                    last_error = httpx.HTTPStatusError(
                        "retryable public derivatives response",
                        request=response.request, response=response,
                    )
                else:
                    response.raise_for_status()
                    value = response.json()
                    if not isinstance(value, (dict, list)):
                        raise ValueError("public derivatives response must be JSON object/list")
                    return value
            if attempt == 0:
                await asyncio.sleep(0.2)
        assert last_error is not None
        raise last_error

    def _parse_bulk(self, bulk, symbols, output, errors):
        observed = self.clock().astimezone(UTC)
        wanted = {symbol.value.replace("/", ""): symbol for symbol in symbols}
        binance_premium, binance_spot, bybit_linear, bybit_spot = bulk
        if isinstance(binance_premium, list):
            for row in binance_premium:
                symbol = wanted.get(str(row.get("symbol")))
                if symbol is None: continue
                try:
                    output.append(normalize_binance_current_funding(row, symbol=symbol, observed_at=observed))
                    output.append(normalize_price(
                        venue=Venue.BINANCE, symbol=symbol,
                        market_type=DerivativesDataType.PERPETUAL_PRICE,
                        price=row["markPrice"], price_kind=PriceKind.MARK,
                        event_time=utc_ms(row["time"]), observed_at=observed,
                        source="binance_fapi_premium_index", raw=row,
                    ))
                except (KeyError, TypeError, ValueError) as exc:
                    errors.append(f"BINANCE_PREMIUM_PARSE:{symbol.value}:{type(exc).__name__}")
        if isinstance(binance_spot, list):
            for row in binance_spot:
                symbol = wanted.get(str(row.get("symbol")))
                if symbol is None: continue
                try:
                    output.append(normalize_price(
                        venue=Venue.BINANCE, symbol=symbol,
                        market_type=DerivativesDataType.SPOT_PRICE,
                        price=row["price"], price_kind=PriceKind.LAST,
                        event_time=observed, observed_at=observed,
                        source="binance_spot_ticker_price", raw=row,
                    ))
                except (KeyError, TypeError, ValueError) as exc:
                    errors.append(f"BINANCE_SPOT_PARSE:{symbol.value}:{type(exc).__name__}")
        self._parse_bybit_tickers(bybit_linear, wanted, output, errors, observed, linear=True)
        self._parse_bybit_tickers(bybit_spot, wanted, output, errors, observed, linear=False)

    def _parse_bybit_tickers(self, payload, wanted, output, errors, observed, *, linear):
        if not isinstance(payload, dict) or int(payload.get("retCode", -1)) != 0:
            return
        exchange_time = utc_ms(payload.get("time", int(observed.timestamp() * 1000)))
        for row in payload.get("result", {}).get("list", ()):
            symbol = wanted.get(str(row.get("symbol")))
            if symbol is None: continue
            try:
                if linear:
                    output.append(normalize_bybit_current_funding(
                        row, symbol=symbol, exchange_time=exchange_time, observed_at=observed
                    ))
                    output.append(normalize_bybit_current_oi(
                        row, symbol=symbol, exchange_time=exchange_time, observed_at=observed
                    ))
                    output.append(normalize_price(
                        venue=Venue.BYBIT, symbol=symbol,
                        market_type=DerivativesDataType.PERPETUAL_PRICE,
                        price=row["markPrice"], price_kind=PriceKind.MARK,
                        event_time=exchange_time, observed_at=observed,
                        source="bybit_v5_linear_ticker", raw=row,
                    ))
                else:
                    output.append(normalize_price(
                        venue=Venue.BYBIT, symbol=symbol,
                        market_type=DerivativesDataType.SPOT_PRICE,
                        price=row["lastPrice"], price_kind=PriceKind.LAST,
                        event_time=exchange_time, observed_at=observed,
                        source="bybit_v5_spot_ticker", raw=row,
                    ))
            except (KeyError, TypeError, ValueError) as exc:
                errors.append(f"BYBIT_TICKER_PARSE:{symbol.value}:{type(exc).__name__}")

    async def _history(self, client, venue, kind, symbol, url, params, errors):
        label = f"{venue.value}_{kind}_{symbol.value}"
        payload = await self._safe(client, url, params, label, errors)
        if payload is None: return ()
        observed = self.clock().astimezone(UTC)
        try:
            if venue is Venue.BINANCE and kind == "FUNDING":
                return normalize_binance_funding_history(payload, symbol=symbol, observed_at=observed)
            if venue is Venue.BINANCE and kind == "OI":
                return normalize_binance_oi_history(payload, symbol=symbol, observed_at=observed)
            if venue is Venue.BINANCE and kind == "OI_CURRENT":
                return (normalize_binance_current_oi(payload, symbol=symbol, observed_at=observed),)
            if venue is Venue.BYBIT and kind == "FUNDING":
                return normalize_bybit_funding_history(payload, symbol=symbol, observed_at=observed)
            if venue is Venue.BYBIT and kind == "OI":
                return normalize_bybit_oi_history(payload, symbol=symbol, observed_at=observed)
        except (KeyError, TypeError, ValueError) as exc:
            errors.append(f"{label}_PARSE:{type(exc).__name__}:{str(exc)[:120]}")
        return ()
