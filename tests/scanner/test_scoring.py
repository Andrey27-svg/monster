from monster.features.models import FeatureState
from monster.market.models import Symbol
from monster.scanner.models import ScanState
from monster.scanner.scoring import OpportunityScorer
from tests.scanner.helpers import make_snapshot, update_feature_group


def test_quiet_market_gets_low_score() -> None:
    result = OpportunityScorer().score(make_snapshot())

    assert result.score is not None and result.score < 30
    assert result.state is ScanState.QUIET


def test_high_volume_anomaly_only_increases_volume_component() -> None:
    scorer = OpportunityScorer()
    base = make_snapshot()
    anomalous = update_feature_group(
        base,
        "volume",
        volume_ratio=3.0,
        volume_zscore=4.0,
        quote_volume_ratio=3.0,
        quote_volume_zscore=4.0,
    )

    before = scorer.score(base)
    after = scorer.score(anomalous)

    assert after.score is not None and before.score is not None and after.score > before.score
    assert after.components is not None and before.components is not None
    assert after.components.volume > before.components.volume
    for component in ("momentum", "volatility", "trend", "bollinger", "rsi"):
        assert getattr(after.components, component) == getattr(before.components, component)
    assert "volume_ratio_elevated" in after.reasons
    assert "volume_zscore_extreme" in after.reasons


def test_strong_momentum_increases_attention_symmetrically() -> None:
    scorer = OpportunityScorer()
    base = make_snapshot()
    positive = update_feature_group(
        base, "momentum", momentum_5m=1.0, momentum_15m=2.0, momentum_60m=5.0
    )
    negative = update_feature_group(
        base, "momentum", momentum_5m=-1.0, momentum_15m=-2.0, momentum_60m=-5.0
    )

    base_result = scorer.score(base)
    positive_result = scorer.score(positive)
    negative_result = scorer.score(negative)

    assert positive_result.score is not None and base_result.score is not None
    assert positive_result.score > base_result.score
    assert positive_result.components == negative_result.components
    assert "momentum_15m_strong_positive" in positive_result.reasons
    assert "momentum_15m_strong_negative" in negative_result.reasons


def test_strong_fall_can_be_high_attention_without_being_a_signal() -> None:
    snapshot = make_snapshot()
    snapshot = update_feature_group(
        snapshot, "momentum", momentum_5m=-2.0, momentum_15m=-5.0, momentum_60m=-10.0
    )
    snapshot = update_feature_group(
        snapshot,
        "volume",
        volume_ratio=4.0,
        volume_zscore=4.0,
        quote_volume_ratio=4.0,
        quote_volume_zscore=4.0,
    )
    snapshot = update_feature_group(
        snapshot, "volatility", realized_15m=0.004, realized_60m=0.004, atr_14=1.0
    )
    snapshot = update_feature_group(
        snapshot,
        "market_structure",
        distance_from_sma_20=-0.05,
        distance_from_sma_50=-0.08,
        ema_20_vs_ema_50=-0.03,
        distance_from_recent_20_high=-0.1,
        distance_from_recent_20_low=0.0,
    )
    snapshot = update_feature_group(snapshot, "bollinger", position=-0.5, bandwidth=0.1)
    assert snapshot.features is not None
    snapshot = snapshot.model_copy(
        update={"features": snapshot.features.model_copy(update={"rsi_14": 15.0})}
    )

    result = OpportunityScorer().score(snapshot)

    assert result.score is not None and result.score >= 75
    assert result.state is ScanState.HIGH_ATTENTION
    assert "momentum_60m_strong_negative" in result.reasons
    assert "rsi_oversold" in result.reasons


def test_unavailable_feature_snapshot_is_not_scored() -> None:
    insufficient = OpportunityScorer().score(
        make_snapshot(state=FeatureState.INSUFFICIENT_DATA)
    )
    invalid = OpportunityScorer().score(make_snapshot(state=FeatureState.INVALID_DATA))
    stale = OpportunityScorer().score(make_snapshot(fresh=False))

    assert insufficient.state is ScanState.UNAVAILABLE
    assert insufficient.score is None
    assert insufficient.components is None
    assert insufficient.unavailable_reason == "feature_state_insufficient_data"
    assert invalid.state is ScanState.UNAVAILABLE
    assert invalid.score is None
    assert invalid.unavailable_reason == "feature_state_invalid_data"
    assert stale.state is ScanState.UNAVAILABLE
    assert stale.unavailable_reason == "stale_feature_snapshot"


def test_score_is_always_bounded_to_zero_and_100() -> None:
    quiet = OpportunityScorer().score(make_snapshot())
    extreme = update_feature_group(
        make_snapshot(), "momentum", momentum_5m=1e9, momentum_15m=1e9, momentum_60m=1e9
    )
    extreme_result = OpportunityScorer().score(extreme)

    assert 0 <= float(quiet.score or 0) <= 100
    assert 0 <= float(extreme_result.score or 0) <= 100
