from __future__ import annotations

import json
from pathlib import Path

from monster.common.fingerprint import canonical_value, fingerprint
from monster.research_parity.models import BaselineParityArtifact
from monster.research_parity.runner import build_baseline_parity_artifact


class ParityMismatch(AssertionError):
    pass


def artifact_json(artifact: BaselineParityArtifact) -> str:
    return json.dumps(canonical_value(artifact), ensure_ascii=True, sort_keys=True, indent=2) + "\n"


async def verify_golden(path: Path) -> BaselineParityArtifact:
    if not path.is_file():
        raise ParityMismatch(f"golden parity artifact is missing: {path}")
    try:
        expected = BaselineParityArtifact.model_validate_json(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ParityMismatch(f"golden parity artifact is invalid: {exc}") from exc
    actual = await build_baseline_parity_artifact()
    if fingerprint(actual) != fingerprint(expected):
        raise ParityMismatch(
            "baseline-v1 parity mismatch: expected artifact "
            f"{fingerprint(expected)}, observed {fingerprint(actual)}"
        )
    return actual


async def capture_to(path: Path) -> BaselineParityArtifact:
    """Explicit capture to a caller-selected path; never locates or overwrites golden."""
    if path.exists():
        raise FileExistsError(f"refusing to overwrite existing parity artifact: {path}")
    artifact = await build_baseline_parity_artifact()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        artifact_json(artifact),
        encoding="utf-8",
        newline="\n",
    )
    return artifact
