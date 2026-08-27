from __future__ import annotations

from datetime import timedelta

from monster.common.config import Settings
from monster.decision.models import DecisionContext
from monster.forward.protocol import frozen_component_fingerprints
from monster.onchain.models import SourceAccessClass
from monster.onchain.sources import (
    COINPAPRIKA_IDS, CoinPaprikaTokenomicsPilotSource, MempoolBitcoinPilotSource,
    source_audit_registry,
)
from monster.risk.models import RiskEvaluationContext
from tests.onchain.helpers import T0


class FixtureClient:
    def __init__(self): self.request_count = self.network_bytes = 0
    async def text(self, _url): return "blockhash"
    async def json(self, url):
        if "/block/" in url:
            return [{"txid": "tx1", "status": {"block_time": int(T0.timestamp()),
                    "block_height": 10}, "vout": [
                        {"value": 1_500_000_000, "scriptpubkey_address": "bc1known"},
                        {"value": 1, "scriptpubkey_address": "bc1dust"},
                    ]}]
        return {"circulating_supply": 100, "total_supply": 120, "max_supply": 200}


async def test_public_bitcoin_source_normalizes_without_identity_claim():
    values = await MempoolBitcoinPilotSource(FixtureClient()).latest_block_outputs(observed_at=T0)
    assert len(values) == 1 and values[0].amount == 15
    assert values[0].from_entity is None and values[0].to_entity is None


async def test_coinpaprika_supply_is_secondary_partial_evidence():
    value = await CoinPaprikaTokenomicsPilotSource(FixtureClient()).snapshot(
        "bitcoin", observed_at=T0
    )
    assert value.circulating_ratio == 0.5 and value.data_quality.value == "PARTIAL"


def test_source_audit_separates_free_key_and_paid():
    rows = source_audit_registry(T0)
    classes = {item.provider: item.access_class for item in rows}
    assert classes["mempool.space Esplora"] is SourceAccessClass.FREE_PUBLIC
    assert classes["Etherscan"] is SourceAccessClass.API_KEY_REQUIRED
    assert classes["Whale Alert"] is SourceAccessClass.PAID


def test_paid_sources_are_not_activated():
    assert all(not item.activated for item in source_audit_registry(T0)
               if item.access_class is SourceAccessClass.PAID)


def test_all_twelve_tokenomics_ids_are_explicit():
    assert len(COINPAPRIKA_IDS) == 12 and len(set(COINPAPRIKA_IDS.values())) == 12


def test_no_live_decision_wiring():
    assert "onchain" not in DecisionContext.model_fields


def test_no_scanner_wiring():
    from monster.scanner.models import ScanResult
    assert "onchain" not in ScanResult.model_fields


def test_no_risk_wiring():
    assert "onchain" not in RiskEvaluationContext.model_fields


def test_phase86_financial_fingerprints_unchanged_by_foundation():
    values = frozen_component_fingerprints(Settings())
    assert all("onchain" not in key.lower() for key in values)
    assert all("onchain" not in value.lower() for value in values.values())


def test_baseline_fingerprint_does_not_depend_on_foundation():
    before = frozen_component_fingerprints(Settings())["baseline"]
    import monster.onchain.models  # noqa: F401
    after = frozen_component_fingerprints(Settings())["baseline"]
    assert before == after


def test_no_private_api_or_trade_keys():
    from pathlib import Path
    text = Path("src/monster/onchain/sources.py").read_text(encoding="utf-8").lower()
    assert "api_secret" not in text and "signed" not in text and "private api" not in text


def test_no_llm_live_dependency():
    from pathlib import Path
    text = "".join(path.read_text(encoding="utf-8")
                   for path in Path("src/monster/onchain").glob("*.py"))
    assert "openai" not in text.lower() and "llm" not in text.lower()


def test_no_gpu_requirement():
    from pathlib import Path
    text = Path("src/monster/onchain/sources.py").read_text(encoding="utf-8").lower()
    assert "cuda" not in text and "torch" not in text
