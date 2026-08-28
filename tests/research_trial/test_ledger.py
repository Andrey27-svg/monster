from __future__ import annotations

import json
import ast
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from monster.common.fingerprint import fingerprint
from monster.research_trial.models import (
    EvidenceClass, EvidenceMarker, InvalidationReason, ResearchTrialCategory,
    TrialStatus, WorkingTreeState,
)
from monster.research_trial.models import ResearchTrial
from monster.research_trial.repository import ConcurrentWriterError, FileResearchTrialRepository
from monster.research_trial.service import (
    GitState, ResearchTrialService, TrialIntegrityError, TrialLifecycleError,
)


NOW = datetime(2026, 8, 27, 12, 0, tzinfo=UTC)
DATASET = "d" * 64


def service(tmp_path, *, dirty=False):
    return ResearchTrialService(
        FileResearchTrialRepository(tmp_path), now=lambda: NOW,
        git_state=lambda: GitState("a" * 40, WorkingTreeState.DIRTY if dirty else WorkingTreeState.CLEAN),
    )


def values(**updates):
    base = dict(
        trial_id="trial-1", title="Random entry control",
        research_question="Does baseline-v1 beat random entry?",
        hypothesis="baseline-v1 beats matched random entry",
        category=ResearchTrialCategory.RANDOMNESS,
        strategy_id="baseline-v1", strategy_version="baseline-v1",
        universe=("BTC/USDT", "ETH/USDT"), period_start=NOW,
        period_end=NOW + timedelta(days=30), dataset_reference="replay-manifest:test",
        dataset_fingerprint=DATASET, config={"seed_protocol": "v1", "alpha": 1},
        primary_metric="net_pnl_after_costs", secondary_metrics=("max_drawdown",),
        success_criteria="baseline percentile >= 95", failure_criteria="baseline percentile < 95",
        protocol_version="randomness-challenge-v1", master_seed=42,
    )
    return {**base, **updates}


def sealed(tmp_path, **updates):
    item = service(tmp_path)
    item.create(**values(**updates))
    return item, item.seal("trial-1")


def test_deterministic_scientific_fingerprint_and_key_order(tmp_path):
    first, a = sealed(tmp_path / "a", config={"alpha": 1, "beta": 2})
    second, b = sealed(tmp_path / "b", config={"beta": 2, "alpha": 1})
    assert a.trial_fingerprint == b.trial_fingerprint
    assert a.config_fingerprint == b.config_fingerprint
    for field, changed in (("hypothesis", "different"), ("primary_metric", "profit_factor"), ("dataset_fingerprint", "e" * 64)):
        _, other = sealed(tmp_path / field, **{field: changed})
        assert other.trial_fingerprint != a.trial_fingerprint


def test_draft_mutable_but_sealed_immutable_and_no_unseal(tmp_path):
    ledger = service(tmp_path)
    ledger.create(**values())
    changed = ledger.update_draft("trial-1", hypothesis="updated before seal")
    assert changed.hypothesis == "updated before seal"
    ledger.seal("trial-1")
    with pytest.raises(TrialLifecycleError):
        ledger.update_draft("trial-1", hypothesis="too late")
    with pytest.raises(TrialLifecycleError):
        ledger.seal("trial-1")


def test_allowed_lifecycle_and_result_integrity(tmp_path):
    ledger, trial = sealed(tmp_path)
    with pytest.raises(TrialLifecycleError):
        ledger.complete("trial-1", primary_metric_name=trial.primary_metric, primary_metric_value=1)
    assert ledger.start("trial-1").status is TrialStatus.RUNNING
    with pytest.raises(TrialIntegrityError):
        ledger.complete("trial-1", primary_metric_name="changed", primary_metric_value=1)
    result = ledger.complete("trial-1", primary_metric_name=trial.primary_metric, primary_metric_value="12.5")
    assert result.trial_fingerprint == trial.trial_fingerprint
    assert ledger.inspect("trial-1").status is TrialStatus.COMPLETED
    assert ledger.verify("trial-1").valid
    with pytest.raises(TrialLifecycleError):
        ledger.start("trial-1")


@pytest.mark.parametrize("action", ["complete", "invalidate"])
def test_forbidden_transitions(action, tmp_path):
    ledger = service(tmp_path)
    ledger.create(**values())
    with pytest.raises(TrialLifecycleError):
        if action == "complete":
            ledger.complete("trial-1", primary_metric_name="net_pnl_after_costs", primary_metric_value=0)
        else:
            ledger.invalidate("trial-1", reason=InvalidationReason.MANUAL_INVALIDATION)


def test_dirty_git_scientific_rejected_development_marked(tmp_path):
    scientific = service(tmp_path / "science", dirty=True)
    scientific.create(**values())
    with pytest.raises(TrialIntegrityError, match="dirty"):
        scientific.seal("trial-1")
    development = service(tmp_path / "dev", dirty=True)
    development.create(**values(evidence_class=EvidenceClass.DEVELOPMENT))
    trial = development.seal("trial-1")
    assert trial.evidence_marker is EvidenceMarker.NON_SCIENTIFIC
    assert trial.working_tree_state is WorkingTreeState.DIRTY


def test_invalidation_is_durable_and_terminal(tmp_path):
    ledger, _ = sealed(tmp_path)
    invalidated = ledger.invalidate("trial-1", reason=InvalidationReason.DATA_QUALITY, details="gap")
    assert invalidated.status is TrialStatus.INVALIDATED
    events = ledger.repository.read_events("trial-1")
    assert events[-1].details == {"reason": "DATA_QUALITY", "details": "gap"}
    assert ledger.repository.read_sealed("trial-1") is not None
    with pytest.raises(TrialLifecycleError):
        ledger.start("trial-1")


def test_tampering_old_event_breaks_verify(tmp_path):
    ledger, _ = sealed(tmp_path)
    ledger.start("trial-1")
    assert ledger.verify("trial-1").valid
    path = ledger.repository.trial_dir("trial-1") / "events.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    event = json.loads(lines[0]); event["details"]["draft_fingerprint"] = "0" * 64
    lines[0] = json.dumps(event, sort_keys=True, separators=(",", ":"))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    report = ledger.verify("trial-1")
    assert not report.valid
    assert "EVENT_HASH_MISMATCH" in report.issues


def test_tampering_draft_or_sealed_manifest_breaks_verify(tmp_path):
    ledger, _ = sealed(tmp_path)
    directory = ledger.repository.trial_dir("trial-1")
    draft_path = directory / "draft.json"
    draft = json.loads(draft_path.read_text(encoding="utf-8")); draft["notes"] = "tampered"
    draft_path.write_text(json.dumps(draft), encoding="utf-8")
    assert "DRAFT_FINGERPRINT_MISMATCH" in ledger.verify("trial-1").issues

    sealed_path = directory / "sealed.json"
    manifest = json.loads(sealed_path.read_text(encoding="utf-8")); manifest["hypothesis"] = "tampered"
    sealed_path.write_text(json.dumps(manifest), encoding="utf-8")
    assert "TRIAL_FINGERPRINT_MISMATCH" in ledger.verify("trial-1").issues


def test_running_trial_can_be_invalidated(tmp_path):
    ledger, _ = sealed(tmp_path)
    ledger.start("trial-1")
    ledger.invalidate("trial-1", reason=InvalidationReason.PROTOCOL_VIOLATION)
    assert ledger.inspect("trial-1").status is TrialStatus.INVALIDATED
    with pytest.raises(TrialLifecycleError):
        ledger.start("trial-1")


@pytest.mark.parametrize("trial_id", ["../escape", "..\\escape", "C:\\escape", "/absolute", "a/b", "a\\b", ".", ".."])
def test_trial_id_is_a_portable_safe_path_component(tmp_path, trial_id):
    ledger = service(tmp_path)
    with pytest.raises(ValueError, match="trial_id"):
        ledger.create(**values(trial_id=trial_id))
    assert not any(tmp_path.iterdir())


def test_all_timestamps_are_aware_normalized_utc_and_not_scientific_identity(tmp_path):
    plus_three = timezone(timedelta(hours=3))
    local_time = datetime(2026, 8, 27, 15, 0, tzinfo=plus_three)
    first = service(tmp_path / "first")
    draft = first.create(**values(created_at=local_time))
    sealed_first = first.seal("trial-1")
    first.start("trial-1")
    result = first.complete("trial-1", primary_metric_name="net_pnl_after_costs", primary_metric_value=1)
    assert draft.created_at == NOW and draft.created_at.tzinfo is UTC
    assert result.completed_at.tzinfo is UTC
    assert all(event.occurred_at.tzinfo is UTC for event in first.repository.read_events("trial-1"))

    second = ResearchTrial.model_validate({**values(trial_id="trial-2"), "created_at": NOW + timedelta(days=1), "config_fingerprint": fingerprint(values()["config"])})
    assert fingerprint(second.model_copy(update={
        "code_commit": sealed_first.code_commit,
        "evidence_marker": sealed_first.evidence_marker,
    }).scientific_payload()) == sealed_first.trial_fingerprint
    with pytest.raises(ValueError, match="timezone-aware"):
        service(tmp_path / "naive").create(**values(created_at=datetime(2026, 1, 1)))


def test_scientific_start_fails_closed_on_code_or_tree_mismatch_but_artifact_verify_is_portable(tmp_path):
    state = [GitState("a" * 40, WorkingTreeState.CLEAN)]
    ledger = ResearchTrialService(
        FileResearchTrialRepository(tmp_path), now=lambda: NOW, git_state=lambda: state[0]
    )
    ledger.create(**values())
    ledger.seal("trial-1")
    state[0] = GitState("b" * 40, WorkingTreeState.CLEAN)
    assert ledger.verify("trial-1").valid
    assert ledger.verify_environment("trial-1").issues == ("CODE_COMMIT_MISMATCH",)
    with pytest.raises(TrialIntegrityError, match="CODE_COMMIT_MISMATCH"):
        ledger.start("trial-1")
    state[0] = GitState("a" * 40, WorkingTreeState.DIRTY)
    with pytest.raises(TrialIntegrityError, match="WORKING_TREE_DIRTY"):
        ledger.start("trial-1")


def test_development_start_does_not_require_matching_git(tmp_path):
    ledger = service(tmp_path)
    ledger.create(**values(evidence_class=EvidenceClass.DEVELOPMENT))
    ledger.seal("trial-1")
    ledger.git_state = lambda: GitState("b" * 40, WorkingTreeState.DIRTY)
    assert ledger.start("trial-1").status is TrialStatus.RUNNING


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), Decimal("NaN"), Decimal("Infinity")])
def test_non_finite_config_and_result_values_are_rejected(tmp_path, bad):
    ledger = service(tmp_path / "config")
    with pytest.raises(ValueError, match="NaN or Infinity"):
        ledger.create(**values(config={"bad": bad}))
    complete_ledger, _ = sealed(tmp_path / "result")
    complete_ledger.start("trial-1")
    with pytest.raises(ValueError, match="NaN or Infinity"):
        complete_ledger.complete("trial-1", primary_metric_name="net_pnl_after_costs", primary_metric_value=bad)
    assert complete_ledger.repository.read_result("trial-1") is None


def test_finite_numeric_types_have_deterministic_explicit_semantics(tmp_path):
    fingerprints = [fingerprint(ResearchTrial.model_validate({
        **values(trial_id=f"trial-{index}", config={"number": number}),
        "created_at": NOW, "config_fingerprint": fingerprint({"number": number}),
    }).config) for index, number in enumerate((1, 1.0, Decimal("1"), "1", -0.0))]
    assert fingerprints == [fingerprint({"number": value}) for value in (1, 1.0, Decimal("1"), "1", -0.0)]
    assert len(set(fingerprints)) >= 4


def test_single_writer_guard_blocks_conflicting_transition_and_verify_flags_stale_lock(tmp_path):
    ledger, _ = sealed(tmp_path)
    with ledger.repository.writer("trial-1"):
        with pytest.raises(ConcurrentWriterError):
            ledger.start("trial-1")
        report = ledger.verify("trial-1")
        assert not report.valid and "WRITER_LOCK_PRESENT" in report.issues
    assert ledger.start("trial-1").status is TrialStatus.RUNNING


def test_atomic_draft_failure_preserves_previous_artifact_and_event_chain(tmp_path, monkeypatch):
    ledger = service(tmp_path)
    original = ledger.create(**values())
    original_events = ledger.repository.read_events("trial-1")
    monkeypatch.setattr("monster.research_trial.repository.os.fsync", lambda _: (_ for _ in ()).throw(OSError("crash")))
    with pytest.raises(OSError, match="crash"):
        ledger.update_draft("trial-1", hypothesis="must not become visible")
    assert ledger.repository.read_draft("trial-1") == original
    assert ledger.repository.read_events("trial-1") == original_events


def test_partial_event_append_is_never_accepted_as_valid(tmp_path):
    ledger, _ = sealed(tmp_path)
    path = ledger.repository.trial_dir("trial-1") / "events.jsonl"
    with path.open("a", encoding="utf-8") as stream:
        stream.write('{"sequence":3')
    report = ledger.verify("trial-1")
    assert not report.valid
    assert "invalid lifecycle event file" in report.issues[0]


def test_financial_runtime_does_not_import_research_trial():
    from pathlib import Path
    root = Path(__file__).parents[2] / "src" / "monster"
    protected = ("decision", "risk", "paper", "forward", "replay", "scanner", "features", "runtime")
    for folder in protected:
        for path in (root / folder).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            imports = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imports.extend(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imports.append(node.module)
            assert not any(name == "monster.research_trial" or name.startswith("monster.research_trial.") for name in imports), path
