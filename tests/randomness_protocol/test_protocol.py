from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest
from pydantic import ValidationError

from monster.randomness_protocol.models import RandomnessChallengeProtocol
from monster.randomness_protocol.verify import verify_protocol


ARTIFACT = Path("research/protocols/randomness-challenge-v1.json")


def artifact_payload() -> dict:
    return verify_protocol(ARTIFACT).protocol.model_dump(mode="python")


def test_canonical_protocol_artifact_verifies() -> None:
    artifact = verify_protocol(ARTIFACT)
    assert artifact.protocol.protocol_version == "randomness-challenge-protocol-v1"
    assert artifact.protocol.simulation.scientific_simulation_count == 10_000
    assert artifact.protocol_fingerprint == artifact.protocol.scientific_fingerprint


@pytest.mark.parametrize("mutate", [
    lambda p: p["simulation"].update(scientific_simulation_count=0),
    lambda p: p["inference"].update(alpha="0"),
    lambda p: p["inference"].update(alpha="1"),
    lambda p: p.update(primary_metric=""),
    lambda p: p.update(primary_metric="GROSS_PNL_RUB"),
    lambda p: p.update(primary_null="UNKNOWN"),
    lambda p: p.update(secondary_controls=["TIMING_ONLY_RANDOM", "TIMING_ONLY_RANDOM"]),
    lambda p: p["seed"].update(derivation=""),
    lambda p: p["inference"].update(p_value_formula="count(random > baseline) / N"),
    lambda p: p["attempt"].update(matching_unit="EXECUTED_TRADES"),
    lambda p: p["attempt"].update(baseline_budget_event_source="EXECUTED_ENTRIES"),
    lambda p: p["attempt"].update(portfolio_state_semantics="SELECTOR_PRECHECKS_RISK"),
    lambda p: p["attempt"].update(replacement_after_downstream_rejection_forbidden=False),
    lambda p: p["primary_sampling"].update(replacement_policy="WITH_REPLACEMENT"),
    lambda p: p["primary_sampling"].update(insufficient_candidates_policy="REDUCE_K"),
    lambda p: p["primary_sampling"].update(insufficient_candidates_condition="CANDIDATES_EQ_ZERO"),
    lambda p: p["primary_sampling"].update(silent_budget_reduction_forbidden=False),
    lambda p: p["primary_sampling"].update(fallback_to_replacement_forbidden=False),
    lambda p: p["primary_sampling"].update(cross_block_borrowing_forbidden=False),
    lambda p: p["primary_sampling"].update(eligibility_expansion_forbidden=False),
    lambda p: p["primary_sampling"].update(candidate_identity=["symbol", "as_of", "sequence"]),
    lambda p: p["primary_sampling"].update(competing_attempt_order=["symbol", "as_of", "sequence"]),
    lambda p: p["primary_sampling"].update(selection_procedure=["SAMPLE_ANY_ROWS"]),
    lambda p: p["primary_sampling"].update(selection_forbidden_dependencies=[]),
    lambda p: p["primary_sampling"].update(replay_state_dependency="FINAL_PORTFOLIO_STATE"),
    lambda p: p.update(no_lookahead_rules=["NEGATIVE_TIME_SHIFTS_ARE_SCIENTIFIC"]),
])
def test_invalid_scientific_protocol_is_rejected(mutate) -> None:
    payload = artifact_payload()
    mutate(payload)
    with pytest.raises(ValidationError):
        RandomnessChallengeProtocol.model_validate(payload)


def test_scientific_mutation_changes_fingerprint() -> None:
    protocol = verify_protocol(ARTIFACT).protocol
    payload = protocol.model_dump(mode="python")
    payload["simulation"]["scientific_simulation_count"] = 9_999
    changed = RandomnessChallengeProtocol.model_validate(payload)
    assert changed.scientific_fingerprint != protocol.scientific_fingerprint


def test_non_scientific_metadata_does_not_change_fingerprint() -> None:
    protocol = verify_protocol(ARTIFACT).protocol
    changed = protocol.model_copy(update={
        "non_scientific_metadata": {
            "local_path": "C:/Monster", "validation_time": "later", "machine": "different"
        }
    })
    assert changed.scientific_fingerprint == protocol.scientific_fingerprint


def test_primary_contract_is_matched_attempt_blind_random() -> None:
    protocol = verify_protocol(ARTIFACT).protocol
    assert protocol.primary_null.value == "MATCHED_ATTEMPT_BLIND_RANDOM"
    assert protocol.attempt.matching_unit == "ENTRY_ATTEMPTS"
    assert protocol.attempt.block == "UTC_CALENDAR_DAY"
    assert protocol.primary_eligibility == "CHALLENGE_TAPE_BLIND_MARKET_ELIGIBLE"
    assert protocol.only_randomized_component == "ENTRY_SELECTION"
    assert protocol.primary_sampling.replacement_policy == "WITHOUT_REPLACEMENT_WITHIN_UTC_DAY_BLOCK"
    assert protocol.primary_sampling.insufficient_candidates_policy == "INVALIDATE_PRIMARY_TRIAL_FAIL_CLOSED"
    assert protocol.primary_sampling.competing_attempt_order == ("as_of", "symbol", "sequence")
    assert protocol.attempt.replacement_after_downstream_rejection_forbidden is True


@pytest.mark.parametrize("section,field,replacement", [
    ("attempt", "baseline_budget_event_source", "OTHER_EVENT"),
    ("attempt", "portfolio_state_semantics", "OTHER_STATE_RULE"),
    ("attempt", "replacement_after_downstream_rejection_forbidden", False),
    ("primary_sampling", "replacement_policy", "WITH_REPLACEMENT"),
    ("primary_sampling", "candidate_identity", ["symbol", "sequence"]),
    ("primary_sampling", "insufficient_candidates_policy", "REDUCE_K"),
    ("primary_sampling", "insufficient_candidates_condition", "OTHER_CONDITION"),
    ("primary_sampling", "silent_budget_reduction_forbidden", False),
    ("primary_sampling", "fallback_to_replacement_forbidden", False),
    ("primary_sampling", "cross_block_borrowing_forbidden", False),
    ("primary_sampling", "eligibility_expansion_forbidden", False),
    ("primary_sampling", "selection_procedure", ["OTHER_PROCEDURE"]),
    ("primary_sampling", "selection_forbidden_dependencies", ["NONE"]),
    ("primary_sampling", "replay_state_dependency", "NON_CAUSAL"),
    ("primary_sampling", "competing_attempt_order", ["sequence"]),
])
def test_each_sampling_contract_field_is_scientific(
    section: str, field: str, replacement,
) -> None:
    from monster.common.fingerprint import fingerprint

    protocol = verify_protocol(ARTIFACT).protocol
    payload = protocol.scientific_payload()
    changed = deepcopy(payload)
    changed[section][field] = replacement
    assert fingerprint(changed) != protocol.scientific_fingerprint
