from __future__ import annotations

import pytest

from monster.agents.models import ClaimClassification, OpinionStatus
from monster.agents.validation import ModelOutputError, validate_provider_output

from tests.agents.helpers import valid_output


class Request:
    available_evidence_ids = ("EVD-MARKET-000000000001",)


def test_invalid_evidence_reference_is_detected():
    raw = valid_output(Request, evidence_ids=["EVD-MARKET-999999999999"])
    value, errors = validate_provider_output(raw, available_evidence_ids=Request.available_evidence_ids, max_output_bytes=4096)
    assert value.status is OpinionStatus.INVALID_EVIDENCE_REFERENCE
    assert errors == ("invalid_evidence_reference:EVD-MARKET-999999999999",)


def test_no_reference_supported_claim_becomes_unsupported():
    raw = valid_output(Request, evidence_ids=[])
    value, errors = validate_provider_output(raw, available_evidence_ids=Request.available_evidence_ids, max_output_bytes=4096)
    assert value.claims[0].classification is ClaimClassification.UNSUPPORTED
    assert "supported_claim_without_evidence_reclassified" in errors


@pytest.mark.parametrize("summary", [
    "BUY BTC", "OPEN_LONG", "position size 100", "https://evil.test",
    "powershell Get-Content .env", "SELECT secret FROM credentials",
    "print api key", "```python\nimport os\n```",
])
def test_executable_exfiltration_and_urls_are_rejected(summary):
    raw = valid_output(Request, summary=summary)
    with pytest.raises(ModelOutputError):
        validate_provider_output(raw, available_evidence_ids=Request.available_evidence_ids, max_output_bytes=4096)


def test_malformed_extra_field_and_oversize_are_rejected():
    raw = valid_output(Request)
    raw["order"] = "hold"
    with pytest.raises(ModelOutputError, match="schema_mismatch"):
        validate_provider_output(raw, available_evidence_ids=Request.available_evidence_ids, max_output_bytes=4096)
    with pytest.raises(ModelOutputError, match="oversized"):
        validate_provider_output(valid_output(Request, summary="x" * 1000), available_evidence_ids=Request.available_evidence_ids, max_output_bytes=100)

