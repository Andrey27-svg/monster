from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from monster.market_context.models import ContextPilotReport


class ImmutableContextArtifactError(RuntimeError):
    pass


class FileMarketContextRepository:
    """Compact create-once research artifacts; no financial database writes."""

    def __init__(self, root: Path | str = Path("artifacts/phase9_3")) -> None:
        self.root = Path(root)
        self.manifest_path = self.root / "manifest.json"
        self.report_path = self.root / "pilot.json"

    def write_manifest_new(self, payload: dict[str, Any]) -> None:
        self._write_new(self.manifest_path, payload)

    def write_report_new(self, report: ContextPilotReport) -> None:
        self._write_new(self.report_path, report.model_dump(mode="json"))

    def read_report(self) -> ContextPilotReport | None:
        if not self.report_path.exists():
            return None
        return ContextPilotReport.model_validate_json(self.report_path.read_text(encoding="utf-8"))

    @staticmethod
    def _write_new(path: Path, payload: Any) -> None:
        if path.exists():
            raise ImmutableContextArtifactError(f"refusing to overwrite immutable artifact: {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
