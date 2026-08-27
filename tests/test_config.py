import pytest
from pydantic import ValidationError

from monster.common.config import Settings
from monster.market.models import Symbol


def test_settings_can_be_overridden_without_environment() -> None:
    settings = Settings(
        database_required=False,
        market_data_enabled=False,
        market_data_max_age_seconds=5,
    )

    assert settings.database_required is False
    assert settings.market_data_enabled is False
    assert settings.market_data_max_age_seconds == 5


def test_market_universe_is_configurable_and_bounded() -> None:
    configured = ",".join(symbol.value for symbol in tuple(Symbol)[:10])

    settings = Settings(market_symbols=configured)

    assert settings.market_symbols == tuple(Symbol)[:10]


def test_scanner_thresholds_must_be_strictly_increasing() -> None:
    with pytest.raises(ValidationError, match="strictly increasing"):
        Settings(
            scanner_quiet_max_score=55,
            scanner_normal_max_score=55,
            scanner_interesting_max_score=75,
        )


def test_decision_policy_ranges_are_validated() -> None:
    with pytest.raises(ValidationError, match="minimum RSI"):
        Settings(decision_minimum_rsi=80, decision_maximum_rsi=70)

    with pytest.raises(ValidationError, match="partial target"):
        Settings(
            decision_partial_close_reward_risk="2",
            decision_take_profit_reward_risk="2",
        )
