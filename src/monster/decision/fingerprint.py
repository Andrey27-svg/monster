from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from uuid import NAMESPACE_URL, uuid5

from monster.decision.models import DecisionContext


def decision_input_fingerprint(
    context: DecisionContext,
    *,
    version: str,
    policy_snapshot: dict,
) -> str:
    snapshot = context.input_snapshot().model_dump(mode="json")
    feature = deepcopy(snapshot["feature_snapshot"])
    feature.pop("calculated_at", None)
    quality = feature.get("data_quality")
    if isinstance(quality, dict):
        quality.pop("age_seconds", None)
    snapshot["feature_snapshot"] = feature
    snapshot.pop("market_age_seconds", None)
    position = snapshot.get("position")
    if isinstance(position, dict):
        # Repository-generated IDs are audit linkage, not a market/policy input.
        # Excluding them keeps identical isolated accounts semantically reproducible.
        position.pop("position_id", None)
    payload = {
        "symbol": context.symbol.value,
        "as_of": context.as_of.isoformat(),
        "decision_version": version,
        "policy": policy_snapshot,
        "input": snapshot,
    }
    canonical = json.dumps(
        payload,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def deterministic_decision_id(
    *, symbol: str, as_of: str, version: str, fingerprint: str
) -> str:
    return str(
        uuid5(
            NAMESPACE_URL,
            f"monster-decision:{version}:{symbol}:{as_of}:{fingerprint}",
        )
    )


def deterministic_thesis_id(decision_id: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"monster-thesis:{decision_id}"))
