from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from monster.common.fingerprint import fingerprint
from monster.strategy_research_v2.models import HistoricalOverlapAudit, SourceCoverage


def _dt(value: str | None) -> datetime | None:
    if value is None:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def _range(values: list[dict[str, Any]], field: str) -> tuple[datetime | None, datetime | None]:
    timestamps = sorted(value for item in values if (value := _dt(item.get(field))) is not None)
    return (timestamps[0], timestamps[-1]) if timestamps else (None, None)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def audit_available_evidence(
    *,
    derivatives_path: Path | str = Path("artifacts/phase9_2/pilot.json"),
    context_path: Path | str = Path("artifacts/phase9_3/pilot.json"),
    phase911_manifest_path: Path | str = Path("artifacts/phase9_1_1/manifest.json"),
    phase911_comparison_path: Path | str = Path("artifacts/phase9_1_1/comparison.json"),
    audited_at: datetime | None = None,
) -> HistoricalOverlapAudit:
    """Audit immutable artifacts without fetching or synthesizing history."""
    derivatives_path = Path(derivatives_path)
    context_path = Path(context_path)
    phase911_manifest_path = Path(phase911_manifest_path)
    phase911_comparison_path = Path(phase911_comparison_path)
    derivatives = json.loads(derivatives_path.read_text(encoding="utf-8"))
    context = json.loads(context_path.read_text(encoding="utf-8"))
    old_payload = json.loads(phase911_manifest_path.read_text(encoding="utf-8"))
    old_manifest = old_payload.get("manifest", old_payload)
    old_comparison_payload = json.loads(phase911_comparison_path.read_text(encoding="utf-8"))
    old_comparison = old_comparison_payload.get("comparison", old_comparison_payload)

    observations = derivatives.get("observations", [])
    aggregates = context.get("aggregate_candles", [])
    snapshots = derivatives.get("snapshots", [])
    market_snapshot = context.get("snapshot") or {}
    stablecoins = context.get("stablecoin_observations", [])

    funding = [item for item in observations if item.get("data_type") == "FUNDING"]
    oi = [item for item in observations if item.get("data_type") == "OPEN_INTEREST"]
    prices = [item for item in observations if item.get("data_type") in {"SPOT_PRICE", "PERPETUAL_PRICE"}]
    higher = [item for item in aggregates if item.get("status") == "COMPLETE"]
    symbols = {item.get("symbol") for item in observations if item.get("symbol")}
    context_symbols = set((market_snapshot.get("multi_timeframes") or {}).keys())

    funding_start, funding_end = _range(funding, "event_time")
    oi_start, oi_end = _range(oi, "event_time")
    price_start, price_end = _range(prices, "event_time")
    context_start, context_end = _range(higher, "open_time")
    if higher:
        context_end = max(_dt(item.get("close_time")) for item in higher if item.get("close_time"))
    snapshot_times = [_dt(item.get("as_of")) for item in snapshots if item.get("as_of")]
    derivative_snapshot_at = max(snapshot_times) if snapshot_times else None
    market_snapshot_at = _dt(market_snapshot.get("as_of"))
    stable_start, stable_end = _range(stablecoins, "event_time")

    sources = (
        SourceCoverage(
            data_type="SPOT_CANDLES_PHASE9_1_1",
            available_start=_dt(old_manifest.get("dataset_start")),
            available_end=_dt(old_manifest.get("dataset_end")),
            observation_count=int(old_comparison.get("dataset_telemetry", {}).get("candles_loaded", 0)),
            symbols=len(old_manifest.get("symbols", [])),
            provenance=("BACKFILLED",),
            historical_series=True,
            quality="COMPLETE_FOR_OLD_DEVELOPMENT_WINDOW",
            notes=("Not contemporaneous with Phase 9.2/9.3 pilots.",),
        ),
        SourceCoverage(
            data_type="MULTI_TIMEFRAME_CANDLES",
            available_start=context_start,
            available_end=context_end,
            observation_count=len(higher),
            symbols=len(context_symbols),
            provenance=tuple(sorted({str(item.get("provenance")) for item in higher})),
            historical_series=True,
            quality="PARTIAL",
            notes=("48h bounded reconstruction; 1d has no complete candles.",),
        ),
        SourceCoverage(
            data_type="MARKET_CONTEXT_BREADTH_RELATIVE_STRENGTH",
            available_start=market_snapshot_at,
            available_end=market_snapshot_at,
            observation_count=1 if market_snapshot_at else 0,
            symbols=len(context_symbols),
            provenance=tuple(market_snapshot.get("provenance", [])),
            historical_series=False,
            quality="SINGLE_FINAL_SNAPSHOT",
            notes=("No saved point-in-time historical snapshot series.",),
        ),
        SourceCoverage(
            data_type="STABLECOIN_HEALTH",
            available_start=stable_start,
            available_end=stable_end,
            observation_count=len(stablecoins),
            symbols=len({item.get("stablecoin") for item in stablecoins}),
            provenance=tuple(sorted({str(item.get("provenance")) for item in stablecoins})),
            historical_series=False,
            quality="SINGLE_SAMPLE",
            notes=("No historical stablecoin return or volatility series.",),
        ),
        SourceCoverage(
            data_type="DERIVATIVES_FUNDING",
            available_start=funding_start,
            available_end=funding_end,
            observation_count=len(funding),
            symbols=len(symbols),
            provenance=tuple(sorted({str(item.get("provenance")) for item in funding})),
            historical_series=True,
            quality="BACKFILLED_SETTLED_PLUS_FINAL_LIVE",
        ),
        SourceCoverage(
            data_type="DERIVATIVES_OPEN_INTEREST",
            available_start=oi_start,
            available_end=oi_end,
            observation_count=len(oi),
            symbols=len(symbols),
            provenance=tuple(sorted({str(item.get("provenance")) for item in oi})),
            historical_series=True,
            quality="APPROXIMATELY_ONE_HOUR",
        ),
        SourceCoverage(
            data_type="DERIVATIVES_BASIS",
            available_start=price_start,
            available_end=price_end,
            observation_count=len(prices),
            symbols=len(symbols),
            provenance=tuple(sorted({str(item.get("provenance")) for item in prices})),
            historical_series=False,
            quality="SINGLE_FINAL_CROSS_VENUE_SNAPSHOT",
        ),
    )

    # A financial timestamp needs a contemporaneous derivatives snapshot and a
    # stored point-in-time market-context snapshot. Their only saved snapshots
    # are separated by >3 hours, beyond the preregistered 10-minute freshness.
    joint_minutes = 0
    reasons = (
        "NO_HISTORICAL_MARKET_CONTEXT_SNAPSHOT_SERIES",
        "NO_HISTORICAL_STABLECOIN_HEALTH_SERIES",
        "OPEN_INTEREST_HISTORY_APPROXIMATELY_ONE_HOUR",
        "BASIS_HISTORY_SINGLE_SNAPSHOT",
        "DERIVATIVES_AND_MARKET_CONTEXT_SNAPSHOTS_NOT_CONTEMPORANEOUS",
    )
    configured_start = context_start or _dt(context.get("started_at"))
    configured_end = market_snapshot_at or _dt(context.get("completed_at"))
    if configured_start is None or configured_end is None:
        raise ValueError("context artifact has no auditable period")
    dataset_fingerprint = fingerprint({
        "phase9_1_1": _sha256(phase911_manifest_path),
        "phase9_1_1_comparison": _sha256(phase911_comparison_path),
        "phase9_2": _sha256(derivatives_path),
        "phase9_3": _sha256(context_path),
        "policy": "observed_at<=as_of;max_age=600;no-neutral-imputation",
    })
    values = dict(
        version="strategy-research-v2-overlap-audit-v1",
        audited_at=(audited_at or datetime.now(UTC)),
        configured_start=configured_start,
        configured_end=configured_end,
        sources=sources,
        joint_start=None,
        joint_end=None,
        joint_evaluable_minutes=joint_minutes,
        financial_primary_run_allowed=False,
        reason_codes=reasons,
        dataset_fingerprint=dataset_fingerprint,
    )
    return HistoricalOverlapAudit(fingerprint=fingerprint(values), **values)
