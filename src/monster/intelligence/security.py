from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit


Resolver = Callable[[str], Awaitable[tuple[str, ...]]]


def _unsafe_ip(value: str) -> bool:
    address = ipaddress.ip_address(value)
    return not address.is_global


async def resolve_host(host: str) -> tuple[str, ...]:
    loop = asyncio.get_running_loop()
    values = await loop.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return tuple(sorted({item[4][0] for item in values}))


async def validate_public_url(
    url: str,
    *,
    allowed_domains: tuple[str, ...],
    resolver: Resolver = resolve_host,
) -> str:
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("only credential-free https URLs are allowed")
    host = parts.hostname.lower().rstrip(".")
    allowed = {value.lower().rstrip(".") for value in allowed_domains}
    if host not in allowed:
        raise ValueError("URL host is outside registered source allowlist")
    try:
        if _unsafe_ip(host):
            raise ValueError("private/local address is forbidden")
    except ValueError as exc:
        if "does not appear" not in str(exc):
            raise
    addresses = await resolver(host)
    if not addresses or any(_unsafe_ip(value) for value in addresses):
        raise ValueError("source DNS resolved to a non-public address")
    return url
