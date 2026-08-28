from decimal import Decimal

from monster.decision.policy import BaselineDecisionPolicy
from monster.research_parity.runner import decision_contract


def test_decision_contract_covers_baseline_financial_scenarios() -> None:
    values = {item["scenario"]: item for item in decision_contract(BaselineDecisionPolicy())}
    assert values["flat_no_valid_signal"]["action"] == "NO_ACTION"
    assert values["valid_entry"]["action"] == "OPEN_LONG"
    assert values["invalid_scanner_state"]["action"] == "NO_ACTION"
    assert values["stop"]["action"] == "CLOSE"
    assert values["partial_1r"]["action"] == "PARTIAL_CLOSE"
    assert values["partial_1r"]["quantity_fraction"] == str(Decimal("0.5"))
    assert values["full_2r"]["action"] == "CLOSE"
    assert values["max_holding"]["action"] == "CLOSE"
    assert values["opposite_structure"]["action"] == "CLOSE"
    assert values["evaluation_end"]["action"] == "CLOSE"


def test_decision_contract_is_deterministic_and_excludes_ids() -> None:
    first = decision_contract(BaselineDecisionPolicy())
    assert first == decision_contract(BaselineDecisionPolicy())
    text = repr(first)
    assert "excluded-position-id" not in text
    assert "excluded-decision-id" not in text
