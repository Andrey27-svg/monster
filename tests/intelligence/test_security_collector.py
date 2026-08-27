from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest

from monster.intelligence.collector import RSSAtomCollector, parse_feed
from monster.intelligence.security import validate_public_url
from tests.intelligence.helpers import NOW, source


async def public_resolver(host: str) -> tuple[str, ...]:
    return ("93.184.216.34",)


async def private_resolver(host: str) -> tuple[str, ...]:
    return ("127.0.0.1",)


@pytest.mark.parametrize(
    "url",
    ["file:///etc/passwd", "http://official.example.com/feed", "https://user:pass@official.example.com/feed", "https://other.example.com/feed"],
)
async def test_url_safety_rejects_unregistered_or_non_https_urls(url: str) -> None:
    with pytest.raises(ValueError):
        await validate_public_url(url, allowed_domains=("official.example.com",), resolver=public_resolver)


async def test_url_safety_rejects_private_dns_result() -> None:
    with pytest.raises(ValueError, match="non-public"):
        await validate_public_url("https://official.example.com/feed", allowed_domains=("official.example.com",), resolver=private_resolver)


async def test_url_safety_accepts_registered_public_https() -> None:
    assert await validate_public_url("https://official.example.com/feed", allowed_domains=("official.example.com",), resolver=public_resolver) == "https://official.example.com/feed"


def test_parse_rss_and_atom() -> None:
    rss = b"<rss><channel><item><guid>a</guid><title>BTC</title><link>https://example.com/a</link><description>upgrade</description><pubDate>Tue, 11 Aug 2026 12:00:00 GMT</pubDate></item></channel></rss>"
    atom = b"<feed xmlns='http://www.w3.org/2005/Atom'><entry><id>b</id><title>ETH</title><link href='https://example.com/b'/><summary>release</summary><published>2026-08-11T12:00:00Z</published></entry></feed>"
    assert parse_feed(rss, max_items=10)[0].source_document_id == "a"
    assert parse_feed(atom, max_items=10)[0].source_document_id == "b"


@pytest.mark.parametrize("payload", [b"<rss>", b"", b"<!DOCTYPE rss [<!ENTITY x 'x'>]><rss/>" ])
def test_malformed_or_entity_feed_is_rejected(payload: bytes) -> None:
    with pytest.raises(ValueError):
        parse_feed(payload, max_items=10)


async def test_collector_rejects_wrong_mime_type() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, headers={"content-type": "text/html"}, content=b"<rss/>"))
    async with httpx.AsyncClient(transport=transport) as client:
        collector = RSSAtomCollector(source(), client=client, resolver=public_resolver)
        with pytest.raises(ValueError, match="MIME"):
            await collector.poll_latest(observed_at=NOW)


async def test_collector_rejects_oversized_content() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, headers={"content-type": "application/rss+xml", "content-length": "9999"}, content=b"x"))
    async with httpx.AsyncClient(transport=transport) as client:
        collector = RSSAtomCollector(source(), client=client, resolver=public_resolver, max_response_bytes=100)
        with pytest.raises(ValueError, match="exceeds"):
            await collector.poll_latest(observed_at=NOW)


async def test_rate_limit_is_retried_boundedly() -> None:
    calls = 0
    feed = b"<rss><channel><item><guid>a</guid><title>BTC</title><link>https://example.com/a</link><description>upgrade</description></item></channel></rss>"
    def handler(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(200, headers={"content-type": "application/rss+xml"}, content=feed)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        collector = RSSAtomCollector(source(), client=client, resolver=public_resolver, max_retries=1, retry_initial_seconds=0)
        batch = await collector.poll_latest(observed_at=NOW)
    assert batch.retries == 1
    assert batch.rate_limit_events == 1
    assert calls == 2


async def test_redirect_is_not_followed_to_unknown_host() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(302, headers={"location": "https://127.0.0.1/private"}))
    async with httpx.AsyncClient(transport=transport, follow_redirects=False) as client:
        collector = RSSAtomCollector(source(), client=client, resolver=public_resolver, max_retries=0)
        with pytest.raises(ValueError):
            await collector.poll_latest(observed_at=NOW)
