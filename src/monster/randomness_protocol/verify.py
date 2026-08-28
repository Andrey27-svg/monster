from __future__ import annotations

import json
from pathlib import Path

from monster.common.fingerprint import canonical_value
from monster.randomness_protocol.models import RandomnessProtocolArtifact, default_protocol


class ProtocolVerificationError(AssertionError):
    pass


def canonical_protocol_json(artifact: RandomnessProtocolArtifact) -> str:
    return json.dumps(
        canonical_value(artifact), ensure_ascii=True, sort_keys=True,
        separators=(",", ":"), indent=2,
    ) + "\n"


def verify_protocol(path: Path) -> RandomnessProtocolArtifact:
    if not path.is_file():
        raise ProtocolVerificationError(f"protocol artifact is missing: {path}")
    payload = path.read_bytes()
    if b"\r" in payload or not payload.endswith(b"\n"):
        raise ProtocolVerificationError("protocol artifact must use canonical LF endings")
    try:
        artifact = RandomnessProtocolArtifact.model_validate_json(payload)
    except Exception as exc:
        raise ProtocolVerificationError(f"invalid protocol artifact: {exc}") from exc
    if path.read_text(encoding="utf-8") != canonical_protocol_json(artifact):
        raise ProtocolVerificationError("protocol serialization is not canonical")
    return artifact


def capture_default(path: Path) -> RandomnessProtocolArtifact:
    if path.exists():
        raise FileExistsError(f"refusing to overwrite protocol artifact: {path}")
    protocol = default_protocol()
    artifact = RandomnessProtocolArtifact(
        protocol=protocol, protocol_fingerprint=protocol.scientific_fingerprint
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(canonical_protocol_json(artifact), encoding="utf-8", newline="\n")
    return artifact
