from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from monster.common.fingerprint import fingerprint
from monster.strategy_research_v2.audit import audit_available_evidence
from monster.strategy_research_v2.models import OverlapAuditCorrection
from monster.strategy_research_v2.repository import FileStrategyResearchV2Repository


def main() -> None:
    parser = argparse.ArgumentParser(description="Append one metadata-only Phase 9.4 overlap audit correction")
    parser.add_argument("--confirm-metadata-correction", action="store_true")
    parser.add_argument("--root", default="artifacts/phase9_4")
    args = parser.parse_args()
    if not args.confirm_metadata_correction:
        raise SystemExit("explicit --confirm-metadata-correction is required")
    root = Path(args.root)
    original = json.loads((root / "overlap_audit.json").read_text(encoding="utf-8"))
    corrected = audit_available_evidence(audited_at=datetime.now(UTC))
    values = dict(
        version="strategy-research-v2-overlap-audit-correction-v1",
        created_at=datetime.now(UTC),
        corrects_audit_fingerprint=original["fingerprint"],
        reason="Phase 9.1.1 metadata is nested under manifest/comparison wrappers; original audit read top-level fields.",
        corrected_audit=corrected,
        financial_conclusion_changed=False,
    )
    correction = OverlapAuditCorrection(fingerprint=fingerprint(values), **values)
    FileStrategyResearchV2Repository(root).write_audit_correction_new(correction)
    print(json.dumps({
        "correction_fingerprint": correction.fingerprint,
        "corrected_audit_fingerprint": corrected.fingerprint,
        "financial_conclusion_changed": False,
        "joint_evaluable_minutes": corrected.joint_evaluable_minutes,
    }, indent=2))


if __name__ == "__main__":
    main()
