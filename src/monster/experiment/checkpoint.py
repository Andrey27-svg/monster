from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from typing import Any

from monster.experiment.fingerprint import fingerprint
from monster.experiment.models import RunCheckpoint
from monster.experiment.streaming import GateAccumulatorState, StreamingMetricsState
from monster.replay.models import ReplaySourceCursor


def _timestamp(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def upgrade_legacy_checkpoint_payload(progress_payload: dict[str, Any]) -> dict[str, Any]:
    """Verify and normalize a pre-6.7A checkpoint with typed values inside Any maps.

    Older fingerprints were made from Python-mode accumulator dictionaries. JSON
    persistence converted nested datetime/timedelta values to strings, so a later
    validator could not reproduce the hash once a trade populated those fields.
    The old hash is verified against fully typed state before a stable JSON-mode hash
    is emitted. An actually forged checkpoint still fails closed.
    """

    upgraded_progress = deepcopy(progress_payload)
    raw = upgraded_progress.get("latest_checkpoint")
    if not isinstance(raw, dict):
        raise ValueError("progress has no checkpoint payload to upgrade")
    stored_fingerprint = raw.get("checkpoint_fingerprint")
    legacy = {
        key: value for key, value in raw.items() if key != "checkpoint_fingerprint"
    }
    metrics = StreamingMetricsState.model_validate(legacy["metrics_state"])
    gates = GateAccumulatorState.model_validate(legacy["gate_state"])
    legacy["metrics_state"] = metrics.model_dump(mode="python")
    legacy["gate_state"] = gates.model_dump(mode="python")
    legacy["current_simulation_time"] = _timestamp(
        legacy["current_simulation_time"]
    )
    legacy["created_at"] = _timestamp(legacy["created_at"])
    if legacy.get("source_cursor") is not None:
        legacy["source_cursor"] = ReplaySourceCursor.model_validate(
            legacy["source_cursor"]
        )
    if fingerprint(legacy) != stored_fingerprint:
        raise ValueError("legacy run checkpoint fingerprint mismatch")

    stable = {
        **legacy,
        "metrics_state": metrics.model_dump(mode="json"),
        "gate_state": gates.model_dump(mode="json"),
    }
    checkpoint = RunCheckpoint(
        **stable,
        checkpoint_fingerprint=fingerprint(stable),
    )
    upgraded_progress["latest_checkpoint"] = checkpoint.model_dump(mode="json")
    return upgraded_progress
