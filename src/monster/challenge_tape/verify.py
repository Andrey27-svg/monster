from __future__ import annotations

from collections import Counter
from pathlib import Path

from monster.challenge_tape.canonical import canonical_json, extend_content_fingerprint, initial_content_fingerprint
from monster.challenge_tape.models import ChallengeTapeManifest, ChallengeTapeRow
from monster.challenge_tape.reader import ChallengeTapeReader
from monster.common.fingerprint import fingerprint


class ChallengeTapeVerificationError(AssertionError):
    pass


def verify_tape(path: Path) -> ChallengeTapeManifest:
    for name in ("manifest.json", "rows.jsonl"):
        artifact_path = path / name
        if not artifact_path.is_file():
            raise ChallengeTapeVerificationError(f"missing Challenge Tape file: {name}")
        payload = artifact_path.read_bytes()
        if b"\r" in payload or (payload and not payload.endswith(b"\n")):
            raise ChallengeTapeVerificationError(f"non-canonical line endings: {name}")
    try:
        reader = ChallengeTapeReader(path)
        manifest = reader.manifest()
    except Exception as exc:
        raise ChallengeTapeVerificationError(f"invalid Challenge Tape manifest: {exc}") from exc
    if manifest.canonical_schema_fingerprint != fingerprint(ChallengeTapeRow.model_json_schema()):
        raise ChallengeTapeVerificationError("Challenge Tape schema fingerprint mismatch")
    if manifest.scientific_manifest_fingerprint != fingerprint(manifest.scientific_payload()):
        raise ChallengeTapeVerificationError("Challenge Tape scientific manifest mismatch")
    if tuple(sorted(manifest.symbols, key=lambda item: item.value)) != manifest.symbols:
        raise ChallengeTapeVerificationError("Challenge Tape manifest symbols are not canonical")
    manifest_text = (path / "manifest.json").read_text(encoding="utf-8")
    if manifest_text != canonical_json(manifest) + "\n":
        raise ChallengeTapeVerificationError("Challenge Tape manifest serialization is not canonical")
    counts: Counter[str] = Counter()
    content_fp = initial_content_fingerprint()
    previous_key = None
    try:
        for row in reader.rows():
            expected_sequence = counts["rows"] + 1
            if row.sequence != expected_sequence:
                raise ChallengeTapeVerificationError("Challenge Tape sequence is not contiguous")
            if row.candle_close_time > row.as_of:
                raise ChallengeTapeVerificationError("Challenge Tape row uses a future candle")
            if not manifest.start_time <= row.as_of <= manifest.end_time:
                raise ChallengeTapeVerificationError("Challenge Tape row is outside manifest period")
            key = (row.as_of, row.symbol.value, row.sequence)
            if previous_key is not None and key <= previous_key:
                raise ChallengeTapeVerificationError("Challenge Tape rows are not canonically ordered")
            previous_key = key
            if row.symbol not in manifest.symbols:
                raise ChallengeTapeVerificationError("Challenge Tape row symbol is outside manifest")
            if row.timeframe is not manifest.timeframe:
                raise ChallengeTapeVerificationError("Challenge Tape row timeframe mismatch")
            counts["rows"] += 1
            counts[f"symbol:{row.symbol.value}"] += 1
            counts["feature_ready"] += int(row.feature_ready)
            counts["scanner_ready"] += int(row.scanner_ready)
            counts["eligible"] += int(row.baseline_entry_eligible)
            counts["invalid"] += int(not row.feature_ready or not row.scanner_ready)
            content_fp = extend_content_fingerprint(content_fp, row)
    except ChallengeTapeVerificationError:
        raise
    except Exception as exc:
        raise ChallengeTapeVerificationError(f"invalid Challenge Tape row: {exc}") from exc
    expected_counts = {
        "row_count": counts["rows"],
        "per_symbol_row_counts": {
            symbol.value: counts[f"symbol:{symbol.value}"] for symbol in manifest.symbols
        },
        "feature_ready_count": counts["feature_ready"],
        "scanner_ready_count": counts["scanner_ready"],
        "baseline_entry_eligible_count": counts["eligible"],
        "invalid_missing_count": counts["invalid"],
    }
    for field, actual in expected_counts.items():
        if getattr(manifest, field) != actual:
            raise ChallengeTapeVerificationError(f"Challenge Tape {field} mismatch")
    if content_fp != manifest.tape_content_fingerprint:
        raise ChallengeTapeVerificationError("Challenge Tape content fingerprint mismatch")
    return manifest
