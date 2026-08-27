from __future__ import annotations

from datetime import UTC, datetime

from monster.common.fingerprint import fingerprint
from monster.intelligence.models import (
    BackfillCapability,
    FetchMethod,
    OfficialStatus,
    SourceDefinition,
    SourceType,
)


class SourceRegistry:
    """Versioned registry; adapters never hard-code trust or polling policy."""

    def __init__(self, sources: tuple[SourceDefinition, ...]) -> None:
        by_id = {source.source_id: source for source in sources}
        if len(by_id) != len(sources):
            raise ValueError("duplicate source_id")
        self._sources = by_id

    def get(self, source_id: str) -> SourceDefinition:
        try:
            return self._sources[source_id]
        except KeyError as exc:
            raise KeyError(f"unknown source: {source_id}") from exc

    def list(self, *, enabled_only: bool = False) -> tuple[SourceDefinition, ...]:
        values = self._sources.values()
        if enabled_only:
            values = (source for source in values if source.enabled)
        return tuple(sorted(values, key=lambda source: (source.priority, source.source_id)))

    @property
    def fingerprint(self) -> str:
        return fingerprint([source.model_dump(mode="python") for source in self.list()])


def _source(**values) -> SourceDefinition:
    payload = dict(values)
    payload.setdefault("created_at", datetime(2026, 8, 11, tzinfo=UTC))
    payload["config_fingerprint"] = fingerprint({
        key: value for key, value in payload.items() if key != "created_at"
    })
    return SourceDefinition(**payload)


def default_source_registry() -> SourceRegistry:
    """Small verified public set; no authentication, browser or HTML scraping."""
    return SourceRegistry((
        _source(
            source_id="ethereum_foundation_blog",
            source_type=SourceType.OFFICIAL,
            name="Ethereum Foundation Blog",
            canonical_domain="blog.ethereum.org",
            feed_url="https://blog.ethereum.org/feed.xml",
            allowed_domains=("blog.ethereum.org",),
            fetch_method=FetchMethod.RSS,
            official_status=OfficialStatus.OFFICIAL,
            priority=10,
            polling_interval_seconds=300,
            backfill_capability=BackfillCapability.BOUNDED_FEED,
            terms_access_notes="Official public RSS feed documented by Ethereum Foundation.",
        ),
        _source(
            source_id="bitcoin_core_releases",
            source_type=SourceType.OFFICIAL,
            name="Bitcoin Core releases",
            canonical_domain="github.com",
            feed_url="https://github.com/bitcoin/bitcoin/releases.atom",
            allowed_domains=("github.com",),
            fetch_method=FetchMethod.ATOM,
            official_status=OfficialStatus.OFFICIAL,
            priority=20,
            polling_interval_seconds=600,
            backfill_capability=BackfillCapability.BOUNDED_FEED,
            terms_access_notes="Public Atom feed for the official Bitcoin Core repository.",
        ),
        _source(
            source_id="coindesk_rss",
            source_type=SourceType.MEDIA,
            name="CoinDesk RSS",
            canonical_domain="www.coindesk.com",
            feed_url="https://www.coindesk.com/arc/outboundfeeds/rss/",
            allowed_domains=("www.coindesk.com", "coindesk.com"),
            fetch_method=FetchMethod.RSS,
            official_status=OfficialStatus.INDEPENDENT,
            priority=50,
            polling_interval_seconds=300,
            backfill_capability=BackfillCapability.BOUNDED_FEED,
            terms_access_notes="Publisher-provided public RSS feed; feed contents remain untrusted data.",
        ),
    ))
