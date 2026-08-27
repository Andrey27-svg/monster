from __future__ import annotations

from monster.common.fingerprint import fingerprint


UNIVERSE_POLICY_VERSION = "point-in-time-universe-v1"
UNIVERSE_POLICY_CONFIG = {
    "listing_boundary": "inclusive",
    "trading_end_boundary": "exclusive",
    "known_at_time_requires": ["effective_at<=as_of", "observed_at<=as_of", "recorded_at<=as_of"],
    "validated_history_requires": ["effective_at<=as_of", "explicit_provenance"],
    "research_market_types": ["SPOT"],
    "eligible_status": "TRADING",
    "data_requirements": [
        "price_history", "volume_history", "candle_history",
        "minimum_history", "liquidity_evidence", "no_critical_gaps",
    ],
    "liquidity_thresholds": None,
    "ticker_identity_merge": False,
}
UNIVERSE_POLICY_FINGERPRINT = fingerprint(
    {"version": UNIVERSE_POLICY_VERSION, "config": UNIVERSE_POLICY_CONFIG}
)
