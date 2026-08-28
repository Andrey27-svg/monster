from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest

from monster.challenge_tape.canonical import canonical_json
from monster.challenge_tape.verify import ChallengeTapeVerificationError, verify_tape
from tests.challenge_tape.helpers import builder, spec


@pytest.mark.parametrize("mutation", [
    ("close", "999"), ("volume", "999"), ("candle_close_time", "2030-01-01T00:00:00+00:00"),
    ("symbol", "ETH/USDT"), ("feature", 999), ("scanner_state", "HIGH_ATTENTION"),
    ("scanner_reasons", ["mutated"]), ("baseline_entry_eligible", True), ("sequence", 999),
])
async def test_scientific_row_mutation_fails_closed(tmp_path: Path, mutation) -> None:
    output = tmp_path / "tape"
    await (await builder()).build(spec(), output)
    lines = (output / "rows.jsonl").read_text(encoding="utf-8").splitlines()
    field, value = mutation
    if field == "feature":
        index = next(
            index for index, line in enumerate(lines)
            if json.loads(line).get("features") is not None
        )
        row = json.loads(lines[index])
        row["features"]["rsi_14"] = value
        lines[index] = canonical_json(row)
    else:
        row = json.loads(lines[0])
        row[field] = value
        lines[0] = canonical_json(row)
    (output / "rows.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    with pytest.raises(ChallengeTapeVerificationError):
        verify_tape(output)


async def test_non_scientific_metadata_does_not_change_scientific_fingerprint(tmp_path: Path) -> None:
    output = tmp_path / "tape"
    original = await (await builder()).build(spec(), output)
    path = output / "manifest.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["non_scientific_metadata"] = {
        "local_path": "C:/Monster", "runtime_duration": "999", "build_machine": "different"
    }
    path.write_text(canonical_json(payload) + "\n", encoding="utf-8", newline="\n")
    verified = verify_tape(output)
    assert verified.scientific_manifest_fingerprint == original.scientific_manifest_fingerprint
    assert verified.tape_content_fingerprint == original.tape_content_fingerprint
