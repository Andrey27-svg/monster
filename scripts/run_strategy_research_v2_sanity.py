from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from monster.common.config import Settings
from monster.risk.configuration import risk_policy_from_settings
from monster.strategy_research_v2.audit import audit_available_evidence
from monster.strategy_research_v2.configs import preregistered_v2_strategies
from monster.strategy_research_v2.manifest import make_v2_manifest
from monster.strategy_research_v2.repository import FileStrategyResearchV2Repository
from monster.strategy_research_v2.runner import build_real_artifact_evidence, run_bounded_sanity


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one bounded Phase 9.4 functional sanity pass")
    parser.add_argument("--confirm-bounded-sanity", action="store_true")
    parser.add_argument("--output", default="artifacts/phase9_4")
    args = parser.parse_args()
    if not args.confirm_bounded_sanity:
        raise SystemExit("explicit --confirm-bounded-sanity is required")

    repository = FileStrategyResearchV2Repository(Path(args.output))
    audit = audit_available_evidence(audited_at=datetime.now(UTC))
    strategies = preregistered_v2_strategies()
    risk_policy = risk_policy_from_settings(Settings())
    manifest = make_v2_manifest(
        audit=audit,
        strategies=strategies,
        risk_config=risk_policy.config.model_dump(mode="json"),
        created_at=datetime.now(UTC),
    )

    # Preregistration is durably sealed before any strategy is evaluated.
    repository.write_audit_new(audit.model_dump(mode="json"))
    repository.write_manifest_new(manifest)
    evidence = build_real_artifact_evidence()
    report = run_bounded_sanity(
        manifest=manifest,
        audit=audit,
        strategies=strategies,
        evidence=evidence,
    )
    repository.write_report_new(report)
    repository.write_selection_new(report.candidate_selection.model_dump(mode="json"))
    print(json.dumps({
        "verdict": "PARTIAL",
        "financial_primary_run_executed": False,
        "joint_evaluable_minutes": audit.joint_evaluable_minutes,
        "rows_processed": report.rows_processed,
        "outcome": report.candidate_selection.outcome,
        "manifest_fingerprint": manifest.fingerprint,
        "result_fingerprint": report.result_fingerprint,
    }, indent=2))


if __name__ == "__main__":
    main()
