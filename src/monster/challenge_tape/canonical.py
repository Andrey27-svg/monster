from __future__ import annotations

import json
from typing import Any

from monster.common.fingerprint import canonical_value, fingerprint
from monster.challenge_tape.models import SCHEMA_VERSION, TAPE_VERSION


def canonical_json(value: Any) -> str:
    return json.dumps(
        canonical_value(value), ensure_ascii=True, sort_keys=True, separators=(",", ":")
    )


def initial_content_fingerprint() -> str:
    return fingerprint({"tape_version": TAPE_VERSION, "schema_version": SCHEMA_VERSION})


def extend_content_fingerprint(previous: str, row: Any) -> str:
    return fingerprint({"previous": previous, "row": row})
