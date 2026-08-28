from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest

from monster.common.fingerprint import fingerprint
from monster.research_parity.models import BaselineParityArtifact
from monster.research_parity.normalize import ordered_events
from monster.research_parity.fixture import fixture_candles, fixture_config
from monster.research_parity.runner import build_baseline_parity_artifact
from monster.research_parity.verify import ParityMismatch, capture_to, verify_golden
from monster.replay.models import ExecutionAssumptions
from monster.risk.policy import RiskPolicyConfig


GOLDEN = Path("tests/fixtures/baseline_parity/baseline-v1.json")


async def test_committed_golden_matches_current_baseline() -> None:
    artifact = await verify_golden(GOLDEN)
    assert artifact.manifest.baseline_strategy_id == "baseline-v1"


async def test_end_to_end_trace_is_temporally_safe_and_ordered() -> None:
    artifact = await build_baseline_parity_artifact()
    events = artifact.trace.replay_events
    assert events == ordered_events(events)
    assert all(event["source_candle_close_time"] <= event["as_of"] for event in events)
    assert all(str(event["as_of"]).endswith("+00:00") for event in events)
    assert artifact.manifest.summary["executions"] >= 2
    assert artifact.manifest.summary["completed_trades"] >= 1


async def test_future_candle_mutation_cannot_change_earlier_trace() -> None:
    candles = fixture_candles(fixture_config())
    cutoff = candles[-1].close_time
    mutated = list(candles)
    mutated[-1] = mutated[-1].model_copy(update={
        "close": mutated[-1].close + 7,
        "high": mutated[-1].high + 7,
    })
    original = await build_baseline_parity_artifact(fixture_values=candles)
    changed = await build_baseline_parity_artifact(fixture_values=mutated)
    cutoff_text = cutoff.isoformat()
    original_prefix = tuple(e for e in original.trace.replay_events if e["as_of"] < cutoff_text)
    changed_prefix = tuple(e for e in changed.trace.replay_events if e["as_of"] < cutoff_text)
    assert changed_prefix == original_prefix
    assert changed.manifest.fixture_fingerprint != original.manifest.fixture_fingerprint


@pytest.mark.parametrize("field,value", [
    ("fee_rub", "999"), ("spread_cost_rub", "999"),
    ("execution_price_usdt", "999"), ("quantity", "999"),
])
async def test_financial_execution_mutation_changes_trace(field: str, value: str) -> None:
    artifact = await build_baseline_parity_artifact()
    payload = artifact.trace.model_dump(mode="python")
    mutated = deepcopy(payload)
    event = next(item for item in mutated["replay_events"] if item["execution"] is not None)
    event["execution"][field] = value
    assert fingerprint(mutated) != artifact.manifest.semantic_trace_fingerprint


@pytest.mark.parametrize("field,value", [
    ("stop", "1"), ("target", "999"), ("quantity_fraction", "0.25"),
    ("action", "HOLD"), ("reasons", ("mutated",)),
])
async def test_financial_decision_mutation_changes_trace(field: str, value) -> None:
    artifact = await build_baseline_parity_artifact()
    payload = artifact.trace.model_dump(mode="python")
    mutated = deepcopy(payload)
    mutated["decision_contract"][1][field] = value
    assert fingerprint(mutated) != artifact.manifest.semantic_trace_fingerprint


async def test_nonsemantic_telemetry_format_path_and_uuid_do_not_change_trace() -> None:
    artifact = await build_baseline_parity_artifact()
    wrapper_a = {"trace": artifact.trace, "runtime_seconds": 1, "path": "C:/Monster", "uuid": "a"}
    wrapper_b = {"trace": artifact.trace, "runtime_seconds": 999, "path": "/tmp/x", "uuid": "b"}
    assert fingerprint(wrapper_a["trace"]) == fingerprint(wrapper_b["trace"])


def test_risk_and_execution_config_mutations_change_component_fingerprints() -> None:
    risk = RiskPolicyConfig()
    risk_mutated = risk.model_copy(update={"max_risk_per_thesis_pct": risk.max_risk_per_thesis_pct / 2})
    execution = ExecutionAssumptions()
    execution_mutated = execution.model_copy(update={"fee_bps": execution.fee_bps + 1})
    assert fingerprint(risk_mutated) != fingerprint(risk)
    assert fingerprint(execution_mutated) != fingerprint(execution)


async def test_verify_fails_closed_for_mutated_golden(tmp_path: Path) -> None:
    artifact = await build_baseline_parity_artifact()
    data = artifact.model_dump(mode="json")
    data["manifest"]["summary"]["fees_rub"] = "999"
    path = tmp_path / "mutated.json"
    path.write_text(BaselineParityArtifact.model_validate(data).model_dump_json(), encoding="utf-8")
    with pytest.raises(ParityMismatch, match="parity mismatch"):
        await verify_golden(path)


async def test_capture_writes_canonical_lf_on_every_platform(tmp_path: Path) -> None:
    path = tmp_path / "captured.json"
    await capture_to(path)
    payload = path.read_bytes()
    assert b"\r\n" not in payload
    assert payload.endswith(b"\n")
