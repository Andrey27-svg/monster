from __future__ import annotations

from collections.abc import Sequence
import hashlib
import json

from monster.features.models import FeatureSnapshot
from monster.scanner.models import ScanResult, ScanState
from monster.scanner.scoring import OpportunityScorer


class ScannerService:
    def __init__(self, scorer: OpportunityScorer) -> None:
        self._scorer = scorer

    @property
    def config_fingerprint(self) -> str:
        thresholds = self._scorer.thresholds
        payload = json.dumps(
            {
                "version": "scanner-v1",
                "quiet_max": thresholds.quiet_max,
                "normal_max": thresholds.normal_max,
                "interesting_max": thresholds.interesting_max,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def scan(
        self,
        snapshots: Sequence[FeatureSnapshot],
        *,
        limit: int | None = None,
        min_score: float = 0.0,
    ) -> list[ScanResult]:
        scored = [self._scorer.score(snapshot) for snapshot in snapshots]
        available = sorted(
            (result for result in scored if result.state is not ScanState.UNAVAILABLE),
            key=lambda result: (-float(result.score or 0.0), result.symbol.value),
        )
        ranked = [
            result.model_copy(update={"rank": rank})
            for rank, result in enumerate(available, start=1)
            if result.score is not None and result.score >= min_score
        ]
        unavailable = sorted(
            (result for result in scored if result.state is ScanState.UNAVAILABLE),
            key=lambda result: result.symbol.value,
        )
        results = ranked + unavailable
        return results[:limit] if limit is not None else results
