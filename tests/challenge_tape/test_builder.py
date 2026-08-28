from pathlib import Path

from monster.challenge_tape.reader import ChallengeTapeReader
from monster.challenge_tape.verify import verify_tape
from tests.challenge_tape.helpers import SYMBOLS, builder, spec


async def test_builds_stream_readable_canonical_tape(tmp_path: Path) -> None:
    output = tmp_path / "tape"
    manifest = await (await builder()).build(spec(symbols=tuple(reversed(SYMBOLS))), output)
    verified = verify_tape(output)
    rows = list(ChallengeTapeReader(output).rows())
    assert verified == manifest
    assert manifest.row_count == 134
    assert manifest.per_symbol_row_counts == {"BTC/USDT": 67, "SOL/USDT": 67}
    assert manifest.source_candle_count == 134
    assert 0 < manifest.feature_ready_count < manifest.row_count
    assert 0 < manifest.scanner_ready_count < manifest.row_count
    assert 0 < manifest.baseline_entry_eligible_count < manifest.row_count
    assert manifest.invalid_missing_count > 0
    assert [row.sequence for row in rows] == list(range(1, 135))
    assert all(row.candle_close_time <= row.as_of for row in rows)
    assert all(row.as_of.utcoffset().total_seconds() == 0 for row in rows)
    assert b"\r" not in (output / "rows.jsonl").read_bytes()
    assert b"\r" not in (output / "manifest.json").read_bytes()


async def test_identical_logical_input_is_byte_and_fingerprint_deterministic(tmp_path: Path) -> None:
    first, second = tmp_path / "first", tmp_path / "second"
    first_manifest = await (await builder()).build(
        spec(), first, non_scientific_metadata={"path": "C:/one", "runtime": "1"}
    )
    second_manifest = await (await builder()).build(
        spec(), second, non_scientific_metadata={"path": "/tmp/two", "runtime": "99"}
    )
    assert (first / "rows.jsonl").read_bytes() == (second / "rows.jsonl").read_bytes()
    assert first_manifest.tape_content_fingerprint == second_manifest.tape_content_fingerprint
    assert first_manifest.scientific_manifest_fingerprint == second_manifest.scientific_manifest_fingerprint
    assert first_manifest.non_scientific_metadata != second_manifest.non_scientific_metadata


async def test_existing_output_is_never_overwritten(tmp_path: Path) -> None:
    output = tmp_path / "existing"
    output.mkdir()
    try:
        await (await builder()).build(spec(), output)
    except FileExistsError:
        pass
    else:
        raise AssertionError("build silently overwrote an existing artifact")
