from decimal import Decimal
from pathlib import Path

from monster.challenge_tape.reader import ChallengeTapeReader
from tests.challenge_tape.helpers import builder, candles, spec


async def test_future_candle_mutation_does_not_change_past_rows(tmp_path: Path) -> None:
    original_path, changed_path = tmp_path / "original", tmp_path / "changed"
    await (await builder(values=candles())).build(spec(), original_path)
    changed_values = candles(future_bump=Decimal("7"))
    await (await builder(values=changed_values)).build(spec(), changed_path)
    original = list(ChallengeTapeReader(original_path).rows())
    changed = list(ChallengeTapeReader(changed_path).rows())
    future_close = changed_values[next(iter(changed_values))][-1].close_time
    assert [row for row in original if row.as_of < future_close] == [
        row for row in changed if row.as_of < future_close
    ]
    assert original != changed


async def test_visible_candle_mutation_changes_tape_fingerprint(tmp_path: Path) -> None:
    original_path, changed_path = tmp_path / "original", tmp_path / "changed"
    original = await (await builder()).build(spec(), original_path)
    changed = await (await builder(values=candles(visible_bump=Decimal("1")))).build(
        spec(), changed_path
    )
    assert changed.dataset_fingerprint != original.dataset_fingerprint
    assert changed.tape_content_fingerprint != original.tape_content_fingerprint
