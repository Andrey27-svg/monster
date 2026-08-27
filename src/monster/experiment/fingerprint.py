from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import Enum
from typing import Any
from collections.abc import AsyncIterable, Callable
from uuid import NAMESPACE_URL, uuid5


def canonical_value(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return canonical_value(value.model_dump(mode="python"))
    if isinstance(value, dict):
        return {
            str(key): canonical_value(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [canonical_value(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, timedelta):
        return value.total_seconds()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    return value


def fingerprint(value: Any) -> str:
    payload = json.dumps(
        canonical_value(value),
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def deterministic_id(namespace: str, value: Any) -> str:
    return str(uuid5(NAMESPACE_URL, f"monster:{namespace}:{fingerprint(value)}"))


async def fingerprint_async_sequence(
    values: AsyncIterable[Any], *, transform: Callable[[Any], Any] | None = None
) -> str:
    """Hash a canonical JSON list without retaining its elements."""
    digest = hashlib.sha256()
    digest.update(b"[")
    first = True
    async for raw in values:
        if not first:
            digest.update(b",")
        value = transform(raw) if transform is not None else raw
        encoded = json.dumps(
            canonical_value(value),
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        digest.update(encoded)
        first = False
    digest.update(b"]")
    return digest.hexdigest()
