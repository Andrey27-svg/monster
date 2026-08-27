from monster.cli import render_coverage_explain
from monster.decision_quality.classifier import DecisionQualityClassifier
from monster.decision_quality.models import DecisionProcessQuality, QualityReason
from monster.integrity.coverage import (
    experiment_calendar_coverage,
    recorded_runtime_coverage,
)
from tests.phase9_5_1.test_quality_missed_safety import evidence


def test_coverage_explain_render_distinguishes_durable_denominators() -> None:
    metrics = (
        recorded_runtime_coverage(
            live_seconds=108_334,
            calendar_seconds=790_957,
            window="2026-08-11T14:38:06Z..2026-08-20T18:20:43Z",
        ),
        experiment_calendar_coverage(
            live_seconds=234_464,
            wall_seconds=790_957,
            window="experiment",
        ),
    )
    rendered = render_coverage_explain(
        {"metrics": [item.model_dump(mode="json") for item in metrics]}
    )
    assert "108334" in rendered and "234464" in rendered
    assert "13.6966%" in rendered and "29.6431%" in rendered
    assert rendered.count("does NOT mean exchange-history coverage") == 2


def test_missing_scanner_confirmations_have_exact_reason_code() -> None:
    value = evidence(
        momentum_confirmed=None,
        trend_confirmed=None,
        volume_confirmed=None,
        breakout_confirmed=None,
    )
    quality, reasons, _ = DecisionQualityClassifier().classify_process(value)
    assert quality is DecisionProcessQuality.UNKNOWN
    assert reasons == (
        QualityReason.DATA_QUALITY_LIMITATION,
        QualityReason.SCANNER_CONFIRMATIONS_NOT_FROZEN,
    )
