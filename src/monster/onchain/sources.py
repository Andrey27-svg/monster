from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx

from monster.onchain.models import (
    DataQuality,
    ObservationType,
    OnChainObservation,
    SourceAccessClass,
    SourceAuditRecord,
    SourceReliabilityCategory,
    TokenomicsSnapshot,
    TransferDirection,
)
from monster.runtime.models import IngestionMode


COINPAPRIKA_IDS = {
    "bitcoin": "btc-bitcoin", "ethereum": "eth-ethereum", "solana": "sol-solana",
    "binancecoin": "bnb-binance-coin", "xrp": "xrp-xrp", "dogecoin": "doge-dogecoin",
    "cardano": "ada-cardano", "avalanche-2": "avax-avalanche", "chainlink": "link-chainlink",
    "polkadot": "dot-polkadot", "litecoin": "ltc-litecoin", "bitcoin-cash": "bch-bitcoin-cash",
}


def source_audit_registry(checked_at: datetime | None = None) -> tuple[SourceAuditRecord, ...]:
    at = checked_at or datetime.now(UTC)

    def row(**values) -> SourceAuditRecord:
        return SourceAuditRecord(checked_at=at, **values)

    return (
        row(provider="mempool.space Esplora", access_class=SourceAccessClass.FREE_PUBLIC,
            source_category=SourceReliabilityCategory.BLOCKCHAIN_NATIVE, chains=("bitcoin",),
            assets=("bitcoin",), historical_depth="full chain through Esplora endpoints",
            real_time_capability="tip/block polling; no Monster background collector in Phase 9.5",
            rate_limits="public instance limits are operator-controlled and may change",
            licensing_terms_concerns="open-source API; public instance fair-use and attribution review",
            cost="0", reliability="native transaction evidence; address identity is not implied",
            point_in_time_usefulness="high when observed_at and block time are retained", activated=True,
            source_reference="https://github.com/mempool/mempool"),
        row(provider="Solana public mainnet RPC", access_class=SourceAccessClass.FREE_WITH_RATE_LIMIT,
            source_category=SourceReliabilityCategory.BLOCKCHAIN_NATIVE, chains=("solana",),
            assets=("solana",), historical_depth="node-dependent",
            real_time_capability="RPC; bounded experiments only",
            rate_limits="100 requests/10s/IP; 40 per method; 40 concurrent (published)",
            licensing_terms_concerns="official public endpoint is not intended for production applications",
            cost="0", reliability="native data, but public endpoint availability is not guaranteed",
            point_in_time_usefulness="medium with explicit observation time", activated=False,
            source_reference="https://solana.com/docs/references/clusters"),
        row(provider="CoinPaprika Free", access_class=SourceAccessClass.FREE_WITH_RATE_LIMIT,
            source_category=SourceReliabilityCategory.ANALYTICS_PROVIDER, chains=(),
            assets=tuple(COINPAPRIKA_IDS), historical_depth="up to one year daily on Free",
            real_time_capability="up to 10 minute update interval",
            rate_limits="20,000 calls/month on Free plan (published)",
            licensing_terms_concerns="free plan/personal-use and redistribution terms require review before product use",
            cost="0", reliability="secondary supply metadata; conflicts must remain explicit",
            point_in_time_usefulness="medium when provider timestamp and observed_at are retained", activated=True,
            source_reference="https://coinpaprika.com/api/pricing/"),
        row(provider="DefiLlama public API", access_class=SourceAccessClass.FREE_PUBLIC,
            source_category=SourceReliabilityCategory.ANALYTICS_PROVIDER,
            chains=("ethereum", "solana", "other supported protocols"), assets=(),
            historical_depth="endpoint/dataset dependent", real_time_capability="periodic protocol/TVL data",
            rate_limits="public service limits not guaranteed; Pro datasets/API also offered",
            licensing_terms_concerns="endpoint-specific terms and redistribution must be reviewed",
            cost="public endpoints 0; Pro/API datasets paid",
            reliability="secondary protocol analytics, not wallet attribution",
            point_in_time_usefulness="medium when polled and timestamped", activated=False,
            source_reference="https://defillama.com/docs/api"),
        row(provider="Federal Reserve/BLS official calendars",
            access_class=SourceAccessClass.FREE_PUBLIC,
            source_category=SourceReliabilityCategory.PRIMARY_OFFICIAL, chains=(), assets=(),
            historical_depth="published calendars and releases",
            real_time_capability="scheduled event polling; not activated in Phase 9.5 runtime",
            rate_limits="ordinary website access; bounded fetch required",
            licensing_terms_concerns="store structured dates/source references, not full pages",
            cost="0", reliability="primary for schedule; not proof of market impact",
            point_in_time_usefulness="high with announced_at/observed_at and revisions", activated=False,
            source_reference="https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"),
        row(provider="Etherscan", access_class=SourceAccessClass.API_KEY_REQUIRED,
            source_category=SourceReliabilityCategory.ANALYTICS_PROVIDER, chains=("ethereum",),
            assets=("ethereum",), historical_depth="provider/API-plan dependent",
            real_time_capability="API polling", rate_limits="Free: 3 calls/s, 100,000 calls/day (published)",
            licensing_terms_concerns="API key and chain/endpoint eligibility required", cost="free key/paid tiers",
            reliability="chain-indexing provider; labels require independent provenance",
            point_in_time_usefulness="high if collected live", activated=False,
            source_reference="https://docs.etherscan.io/resources/rate-limits"),
        row(provider="Whale Alert", access_class=SourceAccessClass.PAID,
            source_category=SourceReliabilityCategory.ANALYTICS_PROVIDER, chains=(), assets=(),
            historical_depth="plan dependent", real_time_capability="alerts/API",
            rate_limits="plan dependent", licensing_terms_concerns="paid license and redistribution review required",
            cost="paid", reliability="third-party attribution; confidence/provenance still required",
            point_in_time_usefulness="high if licensed and collected live", activated=False,
            source_reference="https://developer.whale-alert.io/pricing.html"),
        row(provider="Tokenomist", access_class=SourceAccessClass.PAID,
            source_category=SourceReliabilityCategory.ANALYTICS_PROVIDER, chains=(), assets=(),
            historical_depth="plan dependent", real_time_capability="unlock schedule API",
            rate_limits="120 requests/minute (published)",
            licensing_terms_concerns="paid/personal/non-commercial and redistribution limits require contract review",
            cost="paid after limited trial", reliability="secondary token unlock provider; official source comparison needed",
            point_in_time_usefulness="high if schedule revisions are retained", activated=False,
            source_reference="https://docs.tokenomist.ai/api-documents/introduction"),
    )


class BoundedPublicClient:
    """Tiny explicit client: one connection, no retries, capped response size."""

    def __init__(self, *, timeout_seconds: float = 10, max_response_bytes: int = 2_000_000):
        self.timeout_seconds = timeout_seconds
        self.max_response_bytes = max_response_bytes
        self.request_count = 0
        self.network_bytes = 0

    async def json(self, url: str) -> Any:
        response = await self._get(url)
        return response.json()

    async def text(self, url: str) -> str:
        response = await self._get(url)
        return response.text.strip()

    async def _get(self, url: str) -> httpx.Response:
        limits = httpx.Limits(max_connections=1, max_keepalive_connections=1)
        async with httpx.AsyncClient(timeout=self.timeout_seconds, limits=limits,
                                     trust_env=False, follow_redirects=False) as client:
            response = await client.get(url, headers={"User-Agent": "Monster-Research-Pilot/9.5"})
            self.request_count += 1
            self.network_bytes += len(response.content)
            if len(response.content) > self.max_response_bytes:
                raise ValueError("research response exceeds configured byte limit")
            response.raise_for_status()
            return response


class MempoolBitcoinPilotSource:
    def __init__(self, client: BoundedPublicClient, base_url: str = "https://mempool.space/api"):
        self.client = client
        self.base_url = base_url.rstrip("/")

    async def latest_block_outputs(self, *, min_btc: Decimal = Decimal("10"),
                                   observed_at: datetime | None = None) -> tuple[OnChainObservation, ...]:
        observed = observed_at or datetime.now(UTC)
        block_hash = await self.client.text(f"{self.base_url}/blocks/tip/hash")
        transactions = await self.client.json(f"{self.base_url}/block/{block_hash}/txs/0")
        values: list[OnChainObservation] = []
        for tx in transactions[:25]:
            status = tx.get("status", {})
            block_time = datetime.fromtimestamp(status["block_time"], tz=UTC)
            for index, output in enumerate(tx.get("vout", ())):
                amount = Decimal(str(output.get("value", 0))) / Decimal("100000000")
                if amount < min_btc:
                    continue
                values.append(OnChainObservation(
                    observation_type=ObservationType.LARGE_TRANSFER,
                    chain="bitcoin", asset_id="bitcoin", token="BTC",
                    tx_hash=tx["txid"], block_height=int(status["block_height"]),
                    block_timestamp=block_time, amount=amount,
                    from_address=None, to_address=output.get("scriptpubkey_address"),
                    direction=TransferDirection.WALLET_TO_WALLET,
                    observed_at=observed, recorded_at=observed,
                    ingestion_mode=IngestionMode.LIVE_OBSERVED,
                    source="mempool.space Esplora",
                    source_reference=f"{self.base_url}/tx/{tx['txid']}#vout:{index}",
                    provenance=("blockchain_native",), confidence=0.95,
                    data_quality=DataQuality.GOOD,
                ))
        return tuple(values)


class CoinPaprikaTokenomicsPilotSource:
    def __init__(self, client: BoundedPublicClient,
                 base_url: str = "https://api.coinpaprika.com/v1"):
        self.client = client
        self.base_url = base_url.rstrip("/")

    async def snapshot(self, asset_id: str, *, observed_at: datetime | None = None) -> TokenomicsSnapshot:
        provider_id = COINPAPRIKA_IDS[asset_id]
        payload = await self.client.json(f"{self.base_url}/tickers/{provider_id}")
        observed = observed_at or datetime.now(UTC)

        def positive(name: str):
            value = payload.get(name)
            return Decimal(str(value)) if value is not None and Decimal(str(value)) > 0 else None

        circulating = positive("circulating_supply")
        maximum = positive("max_supply")
        return TokenomicsSnapshot(
            project_id=provider_id, asset_id=asset_id, as_of=observed,
            max_supply=maximum, circulating_supply=circulating,
            total_supply=positive("total_supply"),
            circulating_ratio=(circulating / maximum if circulating and maximum else None),
            observed_at=observed, recorded_at=observed,
            ingestion_mode=IngestionMode.LIVE_OBSERVED,
            source="CoinPaprika Free", source_reference=f"{self.base_url}/tickers/{provider_id}",
            provenance=("secondary_supply_metadata",), confidence=0.65,
            data_quality=DataQuality.PARTIAL,
        )
