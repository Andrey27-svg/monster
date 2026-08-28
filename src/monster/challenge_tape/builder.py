from __future__ import annotations

import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from monster.challenge_tape.canonical import canonical_json, extend_content_fingerprint, initial_content_fingerprint
from monster.challenge_tape.models import (
    ELIGIBILITY_CONTRACT_VERSION, ChallengeTapeManifest, ChallengeTapeRow,
)
from monster.common.fingerprint import fingerprint
from monster.decision.models import DecisionAction, DecisionContext
from monster.decision.policy import BaselineDecisionPolicy
from monster.features.calculator import FeatureCalculator
from monster.features.models import FeatureState
from monster.market.models import Symbol, Timeframe
from monster.replay.source import ReplayMarketDataset
from monster.scanner.models import ScanState
from monster.scanner.service import ScannerService


class TapeBuildSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    start_time: datetime
    end_time: datetime
    symbols: tuple[Symbol, ...]
    timeframe: Timeframe = Timeframe.ONE_MINUTE

    @field_validator("start_time", "end_time")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Tape bounds must be timezone-aware")
        return value.astimezone(UTC)

    @field_validator("symbols")
    @classmethod
    def canonical_symbols(cls, value: tuple[Symbol, ...]) -> tuple[Symbol, ...]:
        return tuple(sorted(value, key=lambda item: item.value))

    @model_validator(mode="after")
    def valid(self) -> "TapeBuildSpec":
        if self.start_time >= self.end_time:
            raise ValueError("Tape start must precede end")
        if not self.symbols or len(set(self.symbols)) != len(self.symbols):
            raise ValueError("Tape symbols must be non-empty and unique")
        return self


class ChallengeTapeBuilder:
    def __init__(
        self,
        *,
        dataset: ReplayMarketDataset,
        calculator: FeatureCalculator,
        scanner: ScannerService,
        policy: BaselineDecisionPolicy,
    ) -> None:
        self.dataset = dataset
        self.calculator = calculator
        self.scanner = scanner
        self.policy = policy

    async def build(
        self,
        spec: TapeBuildSpec,
        output: Path,
        *,
        non_scientific_metadata: dict | None = None,
    ) -> ChallengeTapeManifest:
        if output.exists():
            raise FileExistsError(f"refusing to overwrite Challenge Tape: {output}")
        started = time.perf_counter()
        output.mkdir(parents=True)
        rows_path = output / "rows.jsonl"
        counts: Counter[str] = Counter()
        content_fp = initial_content_fingerprint()
        sequence = 0
        with rows_path.open("w", encoding="utf-8", newline="\n") as stream:
            async for row in self.rows(spec):
                sequence += 1
                if row.sequence != sequence:
                    raise ValueError("Challenge Tape sequence is not contiguous")
                stream.write(canonical_json(row) + "\n")
                content_fp = extend_content_fingerprint(content_fp, row)
                counts["rows"] += 1
                counts[f"symbol:{row.symbol.value}"] += 1
                counts["feature_ready"] += int(row.feature_ready)
                counts["scanner_ready"] += int(row.scanner_ready)
                counts["eligible"] += int(row.baseline_entry_eligible)
                counts["invalid"] += int(not row.feature_ready or not row.scanner_ready)
        schema_fp = fingerprint(ChallengeTapeRow.model_json_schema())
        eligibility_fp = fingerprint({
            "version": ELIGIBILITY_CONTRACT_VERSION,
            "baseline_config": self.policy.config,
            "definition": "flat DecisionContext yields DecisionAction.OPEN_LONG",
        })
        manifest_values = dict(
            source_identity=self.dataset.config.source,
            start_time=spec.start_time,
            end_time=spec.end_time,
            symbols=spec.symbols,
            timeframe=spec.timeframe,
            row_count=counts["rows"],
            per_symbol_row_counts={s.value: counts[f"symbol:{s.value}"] for s in spec.symbols},
            source_candle_count=self.dataset.integrity.candle_count,
            feature_ready_count=counts["feature_ready"],
            scanner_ready_count=counts["scanner_ready"],
            baseline_entry_eligible_count=counts["eligible"],
            invalid_missing_count=counts["invalid"],
            dataset_fingerprint=self.dataset.fingerprint,
            feature_config_fingerprint=self.calculator.config_fingerprint,
            scanner_config_fingerprint=self.scanner.config_fingerprint,
            eligibility_contract_fingerprint=eligibility_fp,
            canonical_schema_fingerprint=schema_fp,
            tape_content_fingerprint=content_fp,
        )
        metadata = dict(non_scientific_metadata or {})
        metadata.setdefault("runtime_seconds", str(time.perf_counter() - started))
        provisional = ChallengeTapeManifest(
            **manifest_values,
            scientific_manifest_fingerprint="0" * 64,
            non_scientific_metadata=metadata,
        )
        manifest = provisional.model_copy(update={
            "scientific_manifest_fingerprint": fingerprint(provisional.scientific_payload())
        })
        (output / "manifest.json").write_text(
            canonical_json(manifest) + "\n", encoding="utf-8", newline="\n"
        )
        return manifest

    async def rows(self, spec: TapeBuildSpec):
        sequence = 0
        as_of = spec.start_time
        while as_of <= spec.end_time:
            await self.dataset.prepare(as_of=as_of, history_limit=FeatureCalculator.REQUIRED_CANDLES)
            snapshots = []
            candles = {}
            for symbol in spec.symbols:
                visible = self.dataset.visible_candles(
                    symbol, as_of=as_of, limit=FeatureCalculator.REQUIRED_CANDLES
                )
                candle = visible[-1] if visible else None
                if candle is None:
                    continue
                candles[symbol] = candle
                snapshots.append(self.calculator.calculate(
                    visible, symbol=symbol, timeframe=spec.timeframe, as_of=as_of, now=as_of
                ))
            scans = {item.symbol: item for item in self.scanner.scan(snapshots)}
            for snapshot in sorted(snapshots, key=lambda item: item.symbol.value):
                symbol = snapshot.symbol
                candle = candles[symbol]
                scan = scans[symbol]
                decision = self.policy.decide(DecisionContext(
                    symbol=symbol,
                    as_of=as_of,
                    current_price=candle.close,
                    feature_snapshot=snapshot,
                    scan_result=scan,
                    position=None,
                    thesis=None,
                    market_is_fresh=snapshot.data_quality.is_fresh,
                    market_age_seconds=snapshot.data_quality.age_seconds,
                    freshness_issues=snapshot.data_quality.issues,
                    evaluation_end=False,
                ))
                sequence += 1
                feature_ready = (
                    snapshot.data_quality.state is FeatureState.READY
                    and snapshot.data_quality.is_fresh
                    and snapshot.features is not None
                )
                scanner_ready = scan.state is not ScanState.UNAVAILABLE
                yield ChallengeTapeRow(
                    sequence=sequence, as_of=as_of, symbol=symbol, timeframe=spec.timeframe,
                    candle_open_time=candle.open_time, candle_close_time=candle.close_time,
                    open=candle.open, high=candle.high, low=candle.low, close=candle.close,
                    volume=candle.volume, quote_volume=candle.quote_volume,
                    number_of_trades=candle.number_of_trades, source=candle.source,
                    feature_state=snapshot.data_quality.state.value,
                    feature_ready=feature_ready,
                    feature_readiness_reasons=tuple(sorted(snapshot.data_quality.issues)),
                    data_quality=snapshot.data_quality, features=snapshot.features,
                    scanner_state=scan.state, opportunity_score=scan.score,
                    scanner_reasons=tuple(sorted(scan.reasons)), scanner_components=scan.components,
                    scanner_ready=scanner_ready,
                    blind_market_eligible=bool(candle.is_closed and candle.close_time <= as_of and feature_ready),
                    scanner_conditioned_eligible=bool(
                        feature_ready and scan.state in {ScanState.INTERESTING, ScanState.HIGH_ATTENTION}
                    ),
                    baseline_entry_eligible=decision.action is DecisionAction.OPEN_LONG,
                    baseline_action=decision.action.value,
                    eligibility_reasons=tuple(sorted(decision.reason_codes)),
                )
            as_of += spec.timeframe.duration
