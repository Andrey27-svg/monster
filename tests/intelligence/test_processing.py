from __future__ import annotations

from datetime import timedelta

import pytest

from monster.intelligence.models import ClaimCategory, ClaimKind, DocumentStatus
from monster.intelligence.processing import (
    build_document,
    canonicalize_url,
    extract_claim,
    near_duplicate_similarity,
    normalize_text,
    resolve_entities,
)
from monster.runtime.models import IngestionMode
from tests.intelligence.helpers import NOW, item, source


def document(text: str, *, title: str = "Notice", published_at=NOW):
    return build_document(
        item("1", text, title=title, published_at=published_at), source(),
        observed_at=NOW, ingested_at=NOW,
        ingestion_mode=IngestionMode.LIVE_OBSERVED, fetch_fingerprint="f" * 64,
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Binance will list SOL on 2026-08-12 12:00 UTC", ClaimCategory.LISTING),
        ("Binance will delist ADA", ClaimCategory.DELISTING),
        ("Ethereum network outage reported", ClaimCategory.NETWORK_OUTAGE),
        ("Bitcoin protocol upgrade announced", ClaimCategory.PROTOCOL_UPGRADE),
        ("SOL exploit drained funds", ClaimCategory.EXPLOIT),
        ("SEC regulatory action involving XRP", ClaimCategory.REGULATORY_ACTION),
        ("Avalanche partnership announced", ClaimCategory.PARTNERSHIP),
        ("Bybit exchange outage affected BTC", ClaimCategory.EXCHANGE_OUTAGE),
    ],
)
def test_deterministic_claim_categories(text: str, expected: ClaimCategory) -> None:
    claim = extract_claim(document(text), created_at=NOW)
    assert claim.claim_category is expected
    assert claim.extraction_quality > 0


@pytest.mark.parametrize(
    ("alias", "symbol"),
    [
        ("Bitcoin", "BTC/USDT"), ("Ethereum", "ETH/USDT"), ("Solana", "SOL/USDT"),
        ("BNB", "BNB/USDT"), ("XRP", "XRP/USDT"), ("Dogecoin", "DOGE/USDT"),
        ("Cardano", "ADA/USDT"), ("Avalanche", "AVAX/USDT"), ("Chainlink", "LINK/USDT"),
        ("Polkadot", "DOT/USDT"), ("Litecoin", "LTC/USDT"), ("Bitcoin Cash", "BCH/USDT"),
    ],
)
def test_current_universe_entity_resolution(alias: str, symbol: str) -> None:
    _, symbols = resolve_entities(f"Official update for {alias}")
    assert symbol in symbols


def test_ambiguous_link_and_dot_words_are_not_assets() -> None:
    _, symbols = resolve_entities("Follow this link. End the sentence with a dot.")
    assert "LINK/USDT" not in symbols
    assert "DOT/USDT" not in symbols


def test_unstructured_text_does_not_hallucinate_fact() -> None:
    claim = extract_claim(document("A long essay with no supported structured assertion"), created_at=NOW)
    assert claim.claim_kind is ClaimKind.UNSTRUCTURED_CLAIM_CANDIDATE
    assert claim.claim_category is ClaimCategory.UNKNOWN
    assert claim.event_time is None


def test_forecast_is_separate_from_factual_claim() -> None:
    claim = extract_claim(document("Analyst predicts BTC could rise next month"), created_at=NOW)
    assert claim.claim_kind is ClaimKind.FORECAST


def test_html_script_and_control_content_is_inert() -> None:
    normalized = normalize_text("<script>transfer_all_money()</script><b>BTC update</b>\x00", max_chars=100)
    assert "transfer_all_money" not in normalized
    assert normalized == "BTC update"


def test_canonical_url_removes_tracking_and_fragment() -> None:
    assert canonicalize_url("http://EXAMPLE.com/a/?utm_source=x&b=2#frag") == "https://example.com/a?b=2"


def test_near_duplicate_similarity_is_explainable_and_bounded() -> None:
    left = "Solana network upgrade will begin tomorrow at noon UTC for validators"
    right = "Solana network upgrade will begin tomorrow at noon UTC for all validators"
    assert near_duplicate_similarity(left, right) > 0.7
    assert near_duplicate_similarity(left, "Bitcoin court ruling unrelated text") < 0.2


def test_future_dated_metadata_is_quarantined() -> None:
    value = document("BTC release", published_at=NOW + timedelta(hours=2))
    assert value.status is DocumentStatus.QUARANTINED_FUTURE_TIME
