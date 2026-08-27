from __future__ import annotations

import hashlib
import html
import re
import unicodedata
import uuid
from datetime import UTC, datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from monster.common.fingerprint import fingerprint
from monster.intelligence.collector import COLLECTOR_VERSION, CollectedItem
from monster.intelligence.models import (
    AffectedScope,
    ClaimCandidate,
    ClaimCategory,
    ClaimKind,
    DocumentStatus,
    ExternalDocument,
    ExtractionMethod,
    SourceDefinition,
)
from monster.runtime.models import IngestionMode


NORMALIZATION_VERSION = "text-normalization-v1"
ENTITY_VERSION = "entity-map-v1"
CLAIM_VERSION = "claim-rules-v1"
_NAMESPACE = uuid.UUID("2e274c8c-909c-4c76-a757-201192148647")

_SCRIPT_STYLE = re.compile(r"<(script|style)\b[^>]*>.*?</\1\s*>", re.I | re.S)
_TAGS = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")
_TOKEN = re.compile(r"[\w$]+", re.UNICODE)
_TRACKING = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "ref"}


def canonicalize_url(value: str) -> str:
    parts = urlsplit(value.strip())
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("invalid canonical URL")
    scheme = "https"
    host = parts.hostname.lower().rstrip(".")
    port = f":{parts.port}" if parts.port and parts.port != 443 else ""
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if path != "/":
        path = path.rstrip("/")
    query = urlencode(sorted(
        (key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in _TRACKING
    ))
    return urlunsplit((scheme, host + port, path, query, ""))


def normalize_text(value: str, *, max_chars: int) -> str:
    if len(value.encode("utf-8")) > max_chars * 4:
        raise ValueError("raw document exceeds configured size")
    cleaned = _SCRIPT_STYLE.sub(" ", value)
    cleaned = _TAGS.sub(" ", cleaned)
    cleaned = html.unescape(cleaned)
    cleaned = unicodedata.normalize("NFKC", cleaned)
    cleaned = "".join(char for char in cleaned if char in "\n\t" or ord(char) >= 32)
    cleaned = _SPACE.sub(" ", cleaned).strip()
    if len(cleaned) > max_chars:
        raise ValueError("normalized document exceeds configured size")
    return cleaned


def normalized_tokens(value: str) -> tuple[str, ...]:
    return tuple(token.casefold() for token in _TOKEN.findall(value) if len(token) > 1)


def shingles(value: str, size: int = 3) -> frozenset[tuple[str, ...]]:
    tokens = normalized_tokens(value)
    if len(tokens) < size:
        return frozenset((token,) for token in tokens)
    return frozenset(tuple(tokens[index:index + size]) for index in range(len(tokens) - size + 1))


def near_duplicate_similarity(left: str, right: str) -> float:
    left_set = shingles(left)
    right_set = shingles(right)
    if not left_set and not right_set:
        return 1.0
    if not left_set or not right_set:
        return 0.0
    return len(left_set & right_set) / len(left_set | right_set)


def build_document(
    item: CollectedItem,
    source: SourceDefinition,
    *,
    observed_at: datetime,
    ingested_at: datetime,
    ingestion_mode: IngestionMode,
    fetch_fingerprint: str,
    first_seen_at: datetime | None = None,
    max_raw_chars: int = 200_000,
    max_normalized_chars: int = 100_000,
    future_tolerance_seconds: int = 300,
) -> ExternalDocument:
    raw = item.raw_text
    if len(raw) > max_raw_chars:
        raise ValueError("raw document exceeds configured size")
    normalized = normalize_text(f"{item.title}\n{raw}", max_chars=max_normalized_chars)
    url = canonicalize_url(item.canonical_url)
    content_hash = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    identity = fingerprint({
        "source_id": source.source_id,
        "native_id": item.source_document_id,
        "canonical_url": url,
    })
    # Identity is stable across edits; each immutable content version has its own ID.
    document_id = str(uuid.uuid5(_NAMESPACE, f"{identity}:{content_hash}"))
    status = DocumentStatus.ACTIVE
    if item.published_at and (
        item.published_at - observed_at
    ).total_seconds() > future_tolerance_seconds:
        status = DocumentStatus.QUARANTINED_FUTURE_TIME
    return ExternalDocument(
        document_id=document_id,
        source_id=source.source_id,
        source_document_id=item.source_document_id,
        canonical_url=url,
        title=normalize_text(item.title, max_chars=2_000),
        raw_text=raw,
        normalized_text=normalized,
        author_identity=item.author_identity,
        published_at=item.published_at,
        updated_at=item.updated_at,
        first_seen_at=first_seen_at or observed_at,
        observed_at=observed_at,
        ingested_at=ingested_at,
        ingestion_mode=ingestion_mode,
        language=source.language,
        content_hash=content_hash,
        identity_fingerprint=identity,
        source_version=source.version,
        collector_version=COLLECTOR_VERSION,
        normalization_version=NORMALIZATION_VERSION,
        fetch_fingerprint=fetch_fingerprint,
        cited_urls=tuple(canonicalize_url(url) for url in item.cited_urls if url.startswith(("http://", "https://"))),
        status=status,
    )


_ENTITY_ALIASES: dict[str, tuple[str, str]] = {
    "bitcoin": ("ASSET:BTC", "BTC/USDT"),
    "btc": ("ASSET:BTC", "BTC/USDT"),
    "ethereum": ("ASSET:ETH", "ETH/USDT"),
    "ether": ("ASSET:ETH", "ETH/USDT"),
    "eth": ("ASSET:ETH", "ETH/USDT"),
    "solana": ("ASSET:SOL", "SOL/USDT"),
    "sol": ("ASSET:SOL", "SOL/USDT"),
    "bnb": ("ASSET:BNB", "BNB/USDT"),
    "xrp": ("ASSET:XRP", "XRP/USDT"),
    "ripple": ("ASSET:XRP", "XRP/USDT"),
    "dogecoin": ("ASSET:DOGE", "DOGE/USDT"),
    "doge": ("ASSET:DOGE", "DOGE/USDT"),
    "cardano": ("ASSET:ADA", "ADA/USDT"),
    "ada": ("ASSET:ADA", "ADA/USDT"),
    "avalanche": ("ASSET:AVAX", "AVAX/USDT"),
    "avax": ("ASSET:AVAX", "AVAX/USDT"),
    "chainlink": ("ASSET:LINK", "LINK/USDT"),
    "polkadot": ("ASSET:DOT", "DOT/USDT"),
    "litecoin": ("ASSET:LTC", "LTC/USDT"),
    "ltc": ("ASSET:LTC", "LTC/USDT"),
    "bitcoin cash": ("ASSET:BCH", "BCH/USDT"),
    "bch": ("ASSET:BCH", "BCH/USDT"),
}


def resolve_entities(text: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    lowered = text.casefold()
    entities: set[str] = set()
    symbols: set[str] = set()
    for alias, (entity, symbol) in _ENTITY_ALIASES.items():
        # Avoid dangerous substring mappings such as "sol" in "solution".
        if re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", lowered):
            entities.add(entity)
            symbols.add(symbol)
    if re.search(r"(?<!\w)binance(?!\w)", lowered):
        entities.add("EXCHANGE:BINANCE")
    if re.search(r"(?<!\w)bybit(?!\w)", lowered):
        entities.add("EXCHANGE:BYBIT")
    return tuple(sorted(entities)), tuple(sorted(symbols))


_CATEGORY_RULES: tuple[tuple[ClaimCategory, tuple[str, ...], str], ...] = (
    (ClaimCategory.DELISTING, ("delist", "remove from trading"), "delisting"),
    (ClaimCategory.LISTING, ("will list", "lists ", "listing"), "listing"),
    (ClaimCategory.NETWORK_RECOVERY, ("network restored", "service restored", "resolved"), "network_recovery"),
    (ClaimCategory.NETWORK_OUTAGE, ("network outage", "network unavailable", "service disruption"), "network_outage"),
    (ClaimCategory.EXCHANGE_RECOVERY, ("trading restored", "exchange restored"), "exchange_recovery"),
    (ClaimCategory.EXCHANGE_OUTAGE, ("exchange outage", "trading suspended", "maintenance"), "exchange_outage"),
    (ClaimCategory.HACK, (" hacked", "hack ", "stolen funds"), "hack"),
    (ClaimCategory.EXPLOIT, ("exploit", "drained"), "exploit"),
    (ClaimCategory.VULNERABILITY, ("vulnerability", "security flaw"), "vulnerability"),
    (ClaimCategory.SECURITY_INCIDENT, ("security incident", "breach"), "security_incident"),
    (ClaimCategory.REGULATORY_ACTION, ("regulator", "sec charged", "regulatory action"), "regulatory_action"),
    (ClaimCategory.LEGAL_ACTION, ("lawsuit", "court ruled", "legal action"), "legal_action"),
    (ClaimCategory.PROTOCOL_UPGRADE, ("protocol upgrade", "hard fork", "mainnet upgrade"), "protocol_upgrade"),
    (ClaimCategory.TOKEN_UNLOCK, ("token unlock", "tokens unlock"), "token_unlock"),
    (ClaimCategory.PARTNERSHIP, ("partnership", "partnered with"), "partnership"),
    (ClaimCategory.PRODUCT_RELEASE, ("released version", "launches", "product release"), "product_release"),
    (ClaimCategory.GOVERNANCE_EVENT, ("governance vote", "proposal approved"), "governance_event"),
    (ClaimCategory.CORRECTION, ("correction", "retracted", "we regret the error"), "correction"),
)


def _explicit_event_time(text: str) -> datetime | None:
    match = re.search(r"\b(20\d{2}-\d{2}-\d{2})(?:[ T](\d{2}:\d{2})(?::\d{2})?\s*(?:Z|UTC)?)?\b", text)
    if not match:
        return None
    value = match.group(1) + (f"T{match.group(2)}:00+00:00" if match.group(2) else "T00:00:00+00:00")
    try:
        return datetime.fromisoformat(value).astimezone(UTC)
    except ValueError:
        return None


def extract_claim(document: ExternalDocument, *, created_at: datetime) -> ClaimCandidate:
    text = document.normalized_text
    lowered = text.casefold()
    entities, symbols = resolve_entities(text)
    category = ClaimCategory.UNKNOWN
    predicate = "unstructured"
    method = ExtractionMethod.UNSTRUCTURED
    quality = 0.2
    for candidate, keywords, normalized_predicate in _CATEGORY_RULES:
        if any(keyword in lowered for keyword in keywords):
            category = candidate
            predicate = normalized_predicate
            method = ExtractionMethod.DETERMINISTIC_RULE
            quality = 0.75 if entities else 0.55
            break
    kind = ClaimKind.FACTUAL_CLAIM
    if any(word in lowered for word in ("rumor", "unconfirmed", "reportedly")):
        kind = ClaimKind.RUMOR
        if category is ClaimCategory.UNKNOWN:
            category = ClaimCategory.RUMOR
            predicate = "rumor"
            method = ExtractionMethod.DETERMINISTIC_RULE
            quality = 0.5
    elif any(word in lowered for word in ("forecast", "predicts", "price target", "could rise", "could fall")):
        kind = ClaimKind.FORECAST
    elif any(word in lowered for word in ("opinion", "we believe", "in my view")):
        kind = ClaimKind.OPINION
    elif category is ClaimCategory.UNKNOWN:
        kind = ClaimKind.UNSTRUCTURED_CLAIM_CANDIDATE
    event_time = _explicit_event_time(text)
    claim_payload = {
        "document_id": document.document_id,
        "kind": kind,
        "category": category,
        "entities": entities,
        "symbols": symbols,
        "predicate": predicate,
        "event_time": event_time,
        "version": CLAIM_VERSION,
    }
    claim_fingerprint = fingerprint(claim_payload)
    return ClaimCandidate(
        claim_id=str(uuid.uuid5(_NAMESPACE, claim_fingerprint)),
        document_id=document.document_id,
        source_id=document.source_id,
        claim_kind=kind,
        claim_category=category,
        subject_entities=entities,
        affected_symbols=symbols,
        predicate=predicate,
        event_time=event_time,
        claim_text_reference=document.content_hash,
        extraction_method=method,
        extraction_quality=quality,
        fingerprint=claim_fingerprint,
        version=CLAIM_VERSION,
        created_at=created_at,
    )


def affected_scope(claim: ClaimCandidate) -> AffectedScope:
    if claim.affected_symbols:
        return AffectedScope.ASSET
    if any(value.startswith("EXCHANGE:") for value in claim.subject_entities):
        return AffectedScope.EXCHANGE
    if claim.claim_category in {ClaimCategory.MACRO_EVENT, ClaimCategory.ETF_FUND_FLOW_EVENT}:
        return AffectedScope.MACRO
    return AffectedScope.UNKNOWN
