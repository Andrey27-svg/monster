from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from monster.common.fingerprint import canonical_value
from monster.derivatives.models import AnyObservation, DerivativesPilotReport


class ImmutableArtifactError(RuntimeError):
    pass


class FileDerivativesRepository:
    """Append-only research artifacts; never touches financial PostgreSQL tables."""

    def __init__(self, root: Path | str = Path("artifacts/phase9_2")) -> None:
        self.root = Path(root)
        self.manifest_path = self.root / "manifest.json"
        self.observations_path = self.root / "observations.jsonl"
        self.report_path = self.root / "pilot.json"

    def write_manifest_new(self, payload: dict[str, Any]) -> None:
        self._write_new(self.manifest_path, payload)

    def append_observations(self, values: tuple[AnyObservation, ...]) -> int:
        self.root.mkdir(parents=True, exist_ok=True)
        existing: set[str] = set()
        if self.observations_path.exists():
            for line in self.observations_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    existing.add(str(json.loads(line)["fingerprint"]))
        accepted = [item for item in values if item.fingerprint not in existing]
        if not accepted:
            return 0
        with self.observations_path.open("a", encoding="utf-8", newline="\n") as stream:
            for item in accepted:
                stream.write(json.dumps(
                    canonical_value(item), ensure_ascii=True,
                    sort_keys=True, separators=(",", ":"),
                ) + "\n")
        return len(accepted)

    def write_report_new(self, report: DerivativesPilotReport) -> None:
        self._write_new(self.report_path, report.model_dump(mode="json"))

    def read_report(self) -> DerivativesPilotReport | None:
        if not self.report_path.exists():
            return None
        return DerivativesPilotReport.model_validate_json(
            self.report_path.read_text(encoding="utf-8")
        )

    def read_payload(self) -> dict[str, Any] | None:
        if not self.report_path.exists():
            return None
        return json.loads(self.report_path.read_text(encoding="utf-8"))

    @staticmethod
    def _write_new(path: Path, payload: Any) -> None:
        if path.exists():
            raise ImmutableArtifactError(f"refusing to overwrite immutable artifact: {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
