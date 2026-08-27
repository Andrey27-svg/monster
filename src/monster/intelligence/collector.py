from __future__ import annotations

import asyncio
import hashlib
import random
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Protocol
from urllib.parse import urljoin
from xml.etree import ElementTree

import httpx
from pydantic import BaseModel, ConfigDict, field_validator

from monster.common.fingerprint import fingerprint
from monster.intelligence.models import BackfillStatus, SourceDefinition
from monster.intelligence.security import Resolver, resolve_host, validate_public_url


COLLECTOR_VERSION = "rss-atom-v1"


class CollectedItem(BaseModel):
    model_config = ConfigDict(frozen=True)
    source_document_id: str | None
    canonical_url: str
    title: str
    raw_text: str
    author_identity: str | None = None
    published_at: datetime | None = None
    updated_at: datetime | None = None
    cited_urls: tuple[str, ...] = ()

    @field_validator("published_at", "updated_at")
    @classmethod
    def utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class CollectionBatch(BaseModel):
    model_config = ConfigDict(frozen=True)
    source_id: str
    observed_at: datetime
    items: tuple[CollectedItem, ...]
    fetch_fingerprint: str
    backfill_status: BackfillStatus
    request_count: int = 1
    retries: int = 0
    rate_limit_events: int = 0


class SourceCollector(Protocol):
    source: SourceDefinition
    async def poll_latest(self, *, observed_at: datetime) -> CollectionBatch: ...
    async def backfill(self, *, observed_at: datetime, cursor: str | None = None) -> CollectionBatch: ...
    async def close(self) -> None: ...


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _child_text(node: ElementTree.Element, *names: str) -> str | None:
    wanted = set(names)
    for child in node:
        if _local_name(child.tag) in wanted:
            return "".join(child.itertext()).strip() or None
    return None


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, OverflowError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def parse_feed(payload: bytes, *, max_items: int) -> tuple[CollectedItem, ...]:
    upper = payload[:4096].upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        raise ValueError("DTD/entity declarations are forbidden")
    try:
        root = ElementTree.fromstring(payload)
    except ElementTree.ParseError as exc:
        raise ValueError("malformed XML feed") from exc
    nodes = [node for node in root.iter() if _local_name(node.tag) in {"item", "entry"}]
    items: list[CollectedItem] = []
    for node in nodes[:max_items]:
        title = _child_text(node, "title") or "(untitled)"
        summary = _child_text(node, "content", "encoded", "description", "summary") or ""
        native_id = _child_text(node, "guid", "id")
        author = _child_text(node, "author", "creator")
        link: str | None = None
        cited: list[str] = []
        for child in node:
            if _local_name(child.tag) == "link":
                candidate = child.attrib.get("href") or (child.text or "").strip()
                if candidate.startswith(("http://", "https://")):
                    cited.append(candidate)
                    if link is None or child.attrib.get("rel") in {None, "alternate"}:
                        link = candidate
        if link is None and native_id and native_id.startswith(("http://", "https://")):
            link = native_id
        if not link:
            continue
        items.append(CollectedItem(
            source_document_id=native_id or link,
            canonical_url=link,
            title=title,
            raw_text=summary,
            author_identity=author,
            published_at=_parse_time(_child_text(node, "pubdate", "published", "date")),
            updated_at=_parse_time(_child_text(node, "updated")),
            cited_urls=tuple(dict.fromkeys(cited)),
        ))
    return tuple(items)


class RSSAtomCollector:
    def __init__(
        self,
        source: SourceDefinition,
        *,
        timeout_seconds: float = 15,
        max_response_bytes: int = 2_000_000,
        max_items: int = 100,
        max_retries: int = 2,
        retry_initial_seconds: float = 0.5,
        client: httpx.AsyncClient | None = None,
        resolver: Resolver = resolve_host,
        seed: int = 0,
        max_redirects: int = 2,
    ) -> None:
        if source.feed_url is None:
            raise ValueError("feed collector requires feed_url")
        self.source = source
        self.timeout_seconds = timeout_seconds
        self.max_response_bytes = max_response_bytes
        self.max_items = max_items
        self.max_retries = max_retries
        self.retry_initial_seconds = retry_initial_seconds
        self._client = client or httpx.AsyncClient(
            timeout=timeout_seconds,
            follow_redirects=False,
            headers={"User-Agent": "MonsterSourceIntelligence/0.14 (+public RSS research)"},
        )
        self._owns_client = client is None
        self._resolver = resolver
        self._rng = random.Random(seed)
        self.max_redirects = max_redirects

    async def _fetch(self, observed_at: datetime) -> CollectionBatch:
        url = await validate_public_url(
            self.source.feed_url or "",
            allowed_domains=self.source.allowed_domains or (self.source.canonical_domain,),
            resolver=self._resolver,
        )
        retries = 0
        rate_limits = 0
        requests = 0
        for attempt in range(self.max_retries + 1):
            response = None
            current_url = url
            for redirect_count in range(self.max_redirects + 1):
                requests += 1
                response = await self._client.get(current_url)
                if response.status_code not in {301, 302, 303, 307, 308}:
                    break
                if redirect_count >= self.max_redirects:
                    raise ValueError("feed redirect limit exceeded")
                location = response.headers.get("Location")
                if not location:
                    raise ValueError("feed redirect has no location")
                current_url = await validate_public_url(
                    urljoin(current_url, location),
                    allowed_domains=self.source.allowed_domains or (self.source.canonical_domain,),
                    resolver=self._resolver,
                )
            assert response is not None
            if response.status_code == 429:
                rate_limits += 1
            if response.status_code in {429, 500, 502, 503, 504} and attempt < self.max_retries:
                retries += 1
                retry_after = response.headers.get("Retry-After")
                delay = float(retry_after) if retry_after and retry_after.isdigit() else (
                    self.retry_initial_seconds * (2**attempt) + self._rng.random() * 0.1
                )
                await asyncio.sleep(min(delay, 10))
                continue
            response.raise_for_status()
            content_type = response.headers.get("content-type", "").lower()
            if not any(value in content_type for value in ("xml", "rss", "atom")):
                raise ValueError("unexpected feed MIME type")
            declared = response.headers.get("content-length")
            if declared and int(declared) > self.max_response_bytes:
                raise ValueError("feed response exceeds configured size")
            payload = response.content
            if len(payload) > self.max_response_bytes:
                raise ValueError("feed response exceeds configured size")
            items = parse_feed(payload, max_items=self.max_items)
            if not items:
                raise ValueError("feed contains no usable items")
            return CollectionBatch(
                source_id=self.source.source_id,
                observed_at=observed_at,
                items=items,
                fetch_fingerprint=hashlib.sha256(payload).hexdigest(),
                backfill_status=BackfillStatus.PARTIAL,
                request_count=requests,
                retries=retries,
                rate_limit_events=rate_limits,
            )
        raise RuntimeError("unreachable collector retry state")

    async def poll_latest(self, *, observed_at: datetime) -> CollectionBatch:
        return await self._fetch(observed_at)

    async def backfill(self, *, observed_at: datetime, cursor: str | None = None) -> CollectionBatch:
        # RSS/Atom is explicitly bounded history. Never report COMPLETE.
        return await self._fetch(observed_at)

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()
