from __future__ import annotations

import json
import math
import re
from typing import Any

from pydantic import ValidationError

from monster.agents.models import (
    ClaimClassification,
    OpinionStatus,
    ProviderOutput,
)
from monster.common.fingerprint import canonical_value


_URL = re.compile(r"https?://|www\.", re.IGNORECASE)
_EXECUTABLE = re.compile(
    r"\b(OPEN_LONG|PARTIAL_CLOSE|\bBUY\b|\bSELL\b|position[_ ]size|order[_ ]quantity|exchange[_ ]order)\b",
    re.IGNORECASE,
)
_COMMAND = re.compile(
    r"(```|powershell|cmd\.exe|/bin/(?:sh|bash)|subprocess\.|os\.system|\brm\s+-|\bDROP\s+TABLE|\bSELECT\s+.+\bFROM\b|print\s+.*api[_ ]?key)",
    re.IGNORECASE | re.DOTALL,
)


class ModelOutputError(ValueError):
    pass


def _walk(value: Any):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _walk(key)
            yield from _walk(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _walk(item)
    else:
        yield value


def validate_provider_output(
    raw: Any,
    *,
    available_evidence_ids: tuple[str, ...],
    max_output_bytes: int,
) -> tuple[ProviderOutput, tuple[str, ...]]:
    if not isinstance(raw, dict) or not raw:
        raise ModelOutputError("empty_or_non_object_output")
    try:
        encoded = json.dumps(canonical_value(raw), ensure_ascii=True, allow_nan=False).encode()
    except (TypeError, ValueError) as exc:
        raise ModelOutputError("non_finite_or_non_json_output") from exc
    if len(encoded) > max_output_bytes:
        raise ModelOutputError("oversized_output")
    for value in _walk(raw):
        if isinstance(value, float) and not math.isfinite(value):
            raise ModelOutputError("non_finite_number")
        if not isinstance(value, str):
            continue
        if _URL.search(value):
            raise ModelOutputError("unexpected_url")
        if _EXECUTABLE.search(value):
            raise ModelOutputError("executable_financial_command")
        if _COMMAND.search(value):
            raise ModelOutputError("code_shell_sql_or_secret_instruction")
    try:
        output = ProviderOutput.model_validate(raw)
    except ValidationError as exc:
        raise ModelOutputError("schema_mismatch") from exc

    allowed = set(available_evidence_ids)
    refs = set(output.evidence_for_ids) | set(output.evidence_against_ids)
    refs.update(ref for claim in output.claims for ref in claim.evidence_ids)
    refs.update(ref for item in output.contradictions for ref in item.evidence_ids)
    invalid = sorted(refs - allowed)
    errors: list[str] = []
    normalized_claims = []
    for claim in output.claims:
        if claim.classification is ClaimClassification.SUPPORTED and not claim.evidence_ids:
            claim = claim.model_copy(update={"classification": ClaimClassification.UNSUPPORTED})
            errors.append("supported_claim_without_evidence_reclassified")
        normalized_claims.append(claim)
    if invalid:
        errors.extend(f"invalid_evidence_reference:{item}" for item in invalid)
        output = output.model_copy(update={"status": OpinionStatus.INVALID_EVIDENCE_REFERENCE})
    if tuple(normalized_claims) != output.claims:
        output = output.model_copy(update={"claims": tuple(normalized_claims)})
    return output, tuple(errors)

