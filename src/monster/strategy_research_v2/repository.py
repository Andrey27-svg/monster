from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from monster.strategy_research_v2.models import (
    OverlapAuditCorrection,
    StrategyResearchV2Manifest,
    StrategyResearchV2Report,
)


class ImmutableStrategyResearchV2Error(RuntimeError):
    pass


class FileStrategyResearchV2Repository:
    """Create-once non-financial research artifacts."""

    def __init__(self, root: Path | str = Path("artifacts/phase9_4")) -> None:
        self.root = Path(root)
        self.audit_path = self.root / "overlap_audit.json"
        self.manifest_path = self.root / "manifest.json"
        self.report_path = self.root / "sanity_report.json"
        self.selection_path = self.root / "candidate_selection.json"
        self.audit_correction_path = self.root / "overlap_audit_correction.json"

    def write_audit_new(self, payload: dict[str, Any]) -> None:
        self._write_new(self.audit_path, payload)

    def write_manifest_new(self, manifest: StrategyResearchV2Manifest) -> None:
        self._write_new(self.manifest_path, manifest.model_dump(mode="json"))

    def write_report_new(self, report: StrategyResearchV2Report) -> None:
        self._write_new(self.report_path, report.model_dump(mode="json"))

    def write_selection_new(self, payload: dict[str, Any]) -> None:
        self._write_new(self.selection_path, payload)

    def write_audit_correction_new(self, correction: OverlapAuditCorrection) -> None:
        self._write_new(self.audit_correction_path, correction.model_dump(mode="json"))

    def read_manifest(self) -> StrategyResearchV2Manifest | None:
        if not self.manifest_path.exists():
            return None
        return StrategyResearchV2Manifest.model_validate_json(self.manifest_path.read_text(encoding="utf-8"))

    def read_report(self) -> StrategyResearchV2Report | None:
        if not self.report_path.exists():
            return None
        return StrategyResearchV2Report.model_validate_json(self.report_path.read_text(encoding="utf-8"))

    @staticmethod
    def _write_new(path: Path, payload: Any) -> None:
        if path.exists():
            raise ImmutableStrategyResearchV2Error(f"refusing to overwrite immutable artifact: {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
