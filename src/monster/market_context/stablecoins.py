from __future__ import annotations

import asyncio
import statistics
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Callable

import httpx

from monster.common.fingerprint import fingerprint
from monster.market_context.models import (
    ContextConfig, ProvenanceMode, StablecoinHealthSnapshot,
    StablecoinObservation, StablecoinState, StablecoinValue,
)


COINBASE_EXCHANGE = "https://api.exchange.coinbase.com"
BINANCE_MARKET_DATA = "https://data-api.binance.vision"
KRAKEN_PUBLIC = "https://api.kraken.com"


@dataclass(frozen=True)
class StablecoinCollection:
    observations: tuple[StablecoinObservation, ...]
    errors: tuple[str, ...]
    requests: int


def observation(
    *, stablecoin: str, pair: str, price, event_time: datetime,
    observed_at: datetime, source: str, raw,
    provenance: ProvenanceMode = ProvenanceMode.LIVE_OBSERVED,
) -> StablecoinObservation:
    raw_fp = fingerprint(raw)
    values = dict(
        stablecoin=stablecoin, pair=pair, price=Decimal(str(price)),
        event_time=event_time, observed_at=observed_at, source=source,
        provenance=provenance, raw_fingerprint=raw_fp,
    )
    values["fingerprint"] = fingerprint(values)
    return StablecoinObservation.model_validate(values)


class PublicStablecoinProvider:
    """Three bounded public unsigned GET requests; no financial capability."""

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None,
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC),
                 timeout_seconds: float = 8.0) -> None:
        self.transport = transport
        self.clock = clock
        self.timeout_seconds = timeout_seconds
        self.requests = 0

    async def collect(self) -> StablecoinCollection:
        self.requests = 0
        errors: list[str] = []
        values: list[StablecoinObservation] = []
        async with httpx.AsyncClient(
            timeout=self.timeout_seconds, follow_redirects=False, trust_env=False,
            transport=self.transport, headers={"User-Agent": "Monster-Market-Context/1.0"},
        ) as client:
            responses = await asyncio.gather(
                self._get(client, COINBASE_EXCHANGE + "/products/USDT-USD/ticker", "COINBASE_USDT", errors),
                self._get(client, KRAKEN_PUBLIC + "/0/public/Ticker", "KRAKEN_USDC", errors,
                          params={"pair": "USDCUSD"}),
                self._get(client, BINANCE_MARKET_DATA + "/api/v3/ticker/price", "BINANCE_USDCUSDT", errors,
                          params={"symbol": "USDCUSDT"}),
            )
        observed = self.clock().astimezone(UTC)
        usdt, usdc, cross = responses
        if usdt is not None:
            try:
                event = datetime.fromisoformat(str(usdt["time"]).replace("Z", "+00:00"))
                # A provider clock can be milliseconds ahead of the host clock.  Treat the
                # observation as known no earlier than either timestamp; never move evidence
                # backwards or admit it into an earlier as_of.
                evidence_observed = max(observed, event.astimezone(UTC))
                values.append(observation(
                    stablecoin="USDT", pair="USDT/USD", price=usdt["price"],
                    event_time=event, observed_at=evidence_observed,
                    source="coinbase_exchange_ticker", raw=usdt,
                ))
            except (KeyError, ValueError, TypeError) as exc:
                errors.append(f"COINBASE_USDT_PARSE:{type(exc).__name__}")
        if usdc is not None:
            try:
                if usdc.get("error"):
                    raise ValueError("Kraken returned an error")
                ticker = next(iter(usdc["result"].values()))
                values.append(observation(
                    stablecoin="USDC", pair="USDC/USD", price=ticker["c"][0],
                    event_time=observed, observed_at=observed,
                    source="kraken_public_ticker", raw=usdc,
                ))
            except (KeyError, ValueError, TypeError, StopIteration) as exc:
                errors.append(f"KRAKEN_USDC_PARSE:{type(exc).__name__}")
        if cross is not None:
            try:
                price = Decimal("1") / Decimal(str(cross["price"]))
                values.append(observation(
                    stablecoin="USDT", pair="USDT/USDC", price=price,
                    event_time=observed, observed_at=observed,
                    source="binance_usdcusdt_inverse", raw=cross,
                    provenance=ProvenanceMode.RECONSTRUCTED,
                ))
            except (KeyError, ValueError, TypeError, ArithmeticError) as exc:
                errors.append(f"BINANCE_USDCUSDT_PARSE:{type(exc).__name__}")
        return StablecoinCollection(tuple(values), tuple(sorted(set(errors))), self.requests)

    async def _get(self, client, url, label, errors, params=None):
        self.requests += 1
        try:
            response = await client.get(url, params=params)
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError("stablecoin response must be an object")
            return payload
        except (httpx.HTTPError, ValueError) as exc:
            errors.append(f"{label}:{type(exc).__name__}:{str(exc)[:120]}")
            return None


def stablecoin_snapshot(
    observations: tuple[StablecoinObservation, ...] | list[StablecoinObservation],
    *, as_of: datetime, config: ContextConfig,
) -> StablecoinHealthSnapshot:
    current = as_of.astimezone(UTC)
    visible = [item for item in observations if item.observed_at <= current and item.event_time <= current]
    cross = max(
        (item for item in visible if item.pair == "USDT/USDC"),
        key=lambda item: (item.observed_at, item.fingerprint), default=None,
    )
    direct = {
        coin: [item for item in visible
               if item.stablecoin == coin and item.pair == f"{coin}/USD"]
        for coin in ("USDT", "USDC")
    }
    # The public Binance cross is useful as a fallback only when one USD anchor is
    # present.  The derived side is explicitly RECONSTRUCTED, never LIVE_OBSERVED.
    if cross is not None and bool(direct["USDT"]) != bool(direct["USDC"]):
        anchor_coin = "USDT" if direct["USDT"] else "USDC"
        anchor = max(direct[anchor_coin], key=lambda item: (item.observed_at, item.fingerprint))
        if anchor_coin == "USDT":
            coin, price = "USDC", anchor.price / cross.price
        else:
            coin, price = "USDT", anchor.price * cross.price
        derived = observation(
            stablecoin=coin, pair=f"{coin}/USD", price=price,
            event_time=max(anchor.event_time, cross.event_time),
            observed_at=max(anchor.observed_at, cross.observed_at),
            source=f"reconstructed:{anchor.source}+{cross.source}",
            raw={"anchor": anchor.fingerprint, "cross": cross.fingerprint},
            provenance=ProvenanceMode.RECONSTRUCTED,
        )
        direct[coin].append(derived)
        visible.append(derived)
    result = {}
    issues: list[str] = []
    for stablecoin in ("USDT", "USDC"):
        rows = sorted(
            direct[stablecoin],
            key=lambda item: (item.event_time, item.fingerprint),
        )
        if not rows:
            result[stablecoin] = StablecoinValue(
                stablecoin=stablecoin, stale=True, source_disagreement=False,
                state=StablecoinState.UNKNOWN, quality_issues=("USD_PRICE_UNAVAILABLE",),
            )
            issues.append(f"{stablecoin}_USD_UNAVAILABLE")
            continue
        latest_by_source = {}
        for item in rows:
            latest_by_source[item.source] = item
        prices = [item.price for item in latest_by_source.values()]
        price = Decimal(str(statistics.median(map(float, prices))))
        deviation = price - Decimal("1")
        latest = max(item.observed_at for item in rows)
        stale = (current-latest).total_seconds() > config.stablecoin_stale_seconds
        disagreement = max(prices)-min(prices) > config.stablecoin_source_disagreement if len(prices) > 1 else False
        returns = [float(b.price/a.price-Decimal("1")) for a, b in zip(rows, rows[1:]) if a.price > 0]
        volatility = Decimal(str(statistics.pstdev(returns))) if len(returns) >= 2 else None
        quality = tuple(filter(None, (
            "STALE_STABLECOIN_PRICE" if stale else "",
            "SOURCE_DISAGREEMENT" if disagreement else "",
            "VOLATILITY_HISTORY_INSUFFICIENT" if volatility is None else "",
        )))
        result[stablecoin] = StablecoinValue(
            stablecoin=stablecoin, observed_price_usd=price,
            deviation_from_one=deviation, short_term_volatility=volatility,
            stale=stale, source_disagreement=disagreement,
            sources=tuple(sorted(latest_by_source)),
            provenance=tuple(sorted({item.provenance for item in rows}, key=lambda x: x.value)),
            state=classify_stablecoin(deviation, stale, disagreement, config),
            quality_issues=quality,
        )
    semantic = dict(
        as_of=current, values=result, usdt_usdc=cross.price if cross else None,
        quality_issues=tuple(sorted(set(issues))),
    )
    return StablecoinHealthSnapshot(**semantic, fingerprint=fingerprint(semantic))


def classify_stablecoin(deviation, stale, disagreement, config):
    if deviation is None or stale or disagreement:
        return StablecoinState.UNKNOWN
    absolute = abs(deviation)
    if absolute >= config.stablecoin_severe: return StablecoinState.SEVERE_DEPEG
    if absolute >= config.stablecoin_depeg_risk: return StablecoinState.DEPEG_RISK
    if deviation >= config.stablecoin_slight: return StablecoinState.SLIGHT_PREMIUM
    if deviation <= -config.stablecoin_slight: return StablecoinState.SLIGHT_DISCOUNT
    return StablecoinState.PEGGED
