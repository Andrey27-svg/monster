from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from monster.challenge_tape.models import ChallengeTapeManifest, ChallengeTapeRow, ChallengeTapeSummary


class ChallengeTapeReader:
    def __init__(self, path: Path) -> None:
        self.path = path

    def manifest(self) -> ChallengeTapeManifest:
        return ChallengeTapeManifest.model_validate_json(
            (self.path / "manifest.json").read_text(encoding="utf-8")
        )

    def rows(self) -> Iterator[ChallengeTapeRow]:
        with (self.path / "rows.jsonl").open("r", encoding="utf-8", newline="") as stream:
            for number, line in enumerate(stream, start=1):
                if not line.strip():
                    raise ValueError(f"blank Challenge Tape row at line {number}")
                yield ChallengeTapeRow.model_validate_json(line)

    def summary(self) -> ChallengeTapeSummary:
        manifest = self.manifest()
        counts: Counter[str] = Counter()
        first = last = None
        for row in self.rows():
            first = row.as_of if first is None else first
            last = row.as_of
            counts["rows"] += 1
        denominator = manifest.row_count

        def ratio(numerator: int) -> dict[str, int | str]:
            percentage = (
                Decimal(numerator) * Decimal("100") / Decimal(denominator)
                if denominator else Decimal("0")
            ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            return {"numerator": numerator, "denominator": denominator, "percentage": str(percentage)}

        return ChallengeTapeSummary(
            total_rows=counts["rows"], symbol_count=len(manifest.symbols), symbols=manifest.symbols,
            first_timestamp=first, last_timestamp=last,
            rows_per_symbol=manifest.per_symbol_row_counts,
            source_candle_count=manifest.source_candle_count,
            feature_ready=ratio(manifest.feature_ready_count),
            scanner_ready=ratio(manifest.scanner_ready_count),
            baseline_entry_eligible=ratio(manifest.baseline_entry_eligible_count),
            invalid_missing=ratio(manifest.invalid_missing_count),
            tape_fingerprint=manifest.tape_content_fingerprint,
        )
