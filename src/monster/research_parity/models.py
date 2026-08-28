from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class BaselineSemanticTrace(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: str = "baseline-semantic-trace-v1"
    decision_contract: tuple[dict[str, Any], ...]
    replay_events: tuple[dict[str, Any], ...]


class BaselineParityManifest(BaseModel):
    model_config = ConfigDict(frozen=True)

    harness_version: str
    baseline_strategy_id: str
    replay_config_fingerprint: str = Field(min_length=64, max_length=64)
    fixture_fingerprint: str = Field(min_length=64, max_length=64)
    feature_fingerprint: str = Field(min_length=64, max_length=64)
    scanner_fingerprint: str = Field(min_length=64, max_length=64)
    baseline_config_fingerprint: str = Field(min_length=64, max_length=64)
    risk_config_fingerprint: str = Field(min_length=64, max_length=64)
    execution_assumptions_fingerprint: str = Field(min_length=64, max_length=64)
    semantic_trace_fingerprint: str = Field(min_length=64, max_length=64)
    final_financial_summary_fingerprint: str = Field(min_length=64, max_length=64)
    summary: dict[str, Any]
    coverage_gaps: tuple[str, ...] = ()


class BaselineParityArtifact(BaseModel):
    model_config = ConfigDict(frozen=True)

    artifact_version: str = "baseline-parity-artifact-v1"
    manifest: BaselineParityManifest
    trace: BaselineSemanticTrace
