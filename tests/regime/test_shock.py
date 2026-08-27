from __future__ import annotations

from decimal import Decimal

import pytest

from monster.market.history import HistoricalCrossExchangeObserver
from monster.market.models import Symbol
from monster.market.venue import ExchangeVenue
from monster.regime.config import RegimeConfig
from monster.regime.engine import MarketRegimeEngine
from monster.regime.models import RegimeState, ShockState
from monster.regime.overlay import ShockRiskOverlay
from monster.regime.shock import SystemicShockGuard
from monster.risk.models import RiskAction
from tests.regime.helpers import make_market, one_alt_crash, synchronized_crash


def test_configuration_change_changes_semantic_fingerprint() -> None:
    baseline = RegimeConfig()
    changed = RegimeConfig(caution_threshold=0.31)

    assert baseline.config_fingerprint != changed.config_fingerprint


def base_regime():
    market = make_market(
        return_fn=lambda symbol, index: (
            0.0001
            if (index + list(Symbol).index(symbol)) % 2
            else -0.0001
        )
    )
    return MarketRegimeEngine().calculate(
        market, as_of=market[Symbol.BTC_USDT][-1].close_time
    )


def stressed_regime(level: str):
    value = base_regime()
    if level == "normal":
        return value
    settings = {
        "caution": (-0.025, 0.35, 0.40, 0.30),
        "defensive": (-0.050, 0.80, 0.80, 0.70),
        "halt": (-0.10, 1.00, 1.00, 1.00),
    }
    anchor_return, collapse, correlation, volatility = settings[level]
    breadth = value.breadth.model_copy(
        update={
            "positive_15m": 1.0 - collapse,
            "strong_negative_momentum": collapse,
        }
    )
    btc = value.btc_state.model_copy(
        update={"return_5m": anchor_return, "return_15m": anchor_return}
    )
    eth = value.eth_state.model_copy(
        update={"return_5m": anchor_return, "return_15m": anchor_return}
    )
    return value.model_copy(
        update={
            "regime": RegimeState.BEAR_TREND,
            "trend_score": -collapse,
            "breadth_score": -collapse,
            "correlation_score": correlation,
            "volatility_score": volatility,
            "breadth": breadth,
            "btc_state": btc,
            "eth_state": eth,
        }
    )


@pytest.mark.parametrize(
    ("level", "expected"),
    [
        ("normal", ShockState.NORMAL),
        ("caution", ShockState.CAUTION),
        ("defensive", ShockState.DEFENSIVE),
        ("halt", ShockState.HALT),
    ],
)
def test_shock_states_are_deterministic(level: str, expected: ShockState) -> None:
    result = SystemicShockGuard().evaluate(stressed_regime(level))

    assert result.state is expected
    assert result.raw_state is expected
    assert 0 <= result.shock_score <= 1


def test_synchronized_market_crash_escalates_but_single_alt_crash_does_not() -> None:
    crash_market = make_market(return_fn=synchronized_crash)
    alt_market = make_market(return_fn=one_alt_crash)
    engine = MarketRegimeEngine()
    crash = engine.calculate(
        crash_market, as_of=crash_market[Symbol.BTC_USDT][-1].close_time
    )
    alt = engine.calculate(alt_market, as_of=alt_market[Symbol.BTC_USDT][-1].close_time)

    assert SystemicShockGuard().evaluate(crash).state in {
        ShockState.DEFENSIVE,
        ShockState.HALT,
    }
    assert SystemicShockGuard().evaluate(alt).state in {
        ShockState.NORMAL,
        ShockState.CAUTION,
    }


def test_unknown_is_not_normal_when_critical_data_missing() -> None:
    value = base_regime().model_copy(
        update={"regime": RegimeState.UNCERTAIN, "data_quality_score": 0.5}
    )
    result = SystemicShockGuard().evaluate(value)

    assert result.state is ShockState.UNKNOWN
    assert result.new_risk_multiplier == 0


def test_hysteresis_escalation_recovery_and_no_flapping() -> None:
    config = RegimeConfig(confirmation_steps=2, minimum_dwell_steps=2)
    guard = SystemicShockGuard(config)
    sequence = []
    minute = base_regime().as_of
    for index, level in enumerate(
        ["normal", "caution", "caution", "defensive", "defensive", "halt"]
    ):
        value = stressed_regime(level).model_copy(
            update={"as_of": minute.replace(minute=minute.minute + index)}
        )
        sequence.append(guard.evaluate(value).state)

    assert sequence[:3] == [ShockState.NORMAL, ShockState.NORMAL, ShockState.CAUTION]
    assert sequence[4] is ShockState.DEFENSIVE
    assert sequence[-1] is ShockState.HALT

    # Alternating borderline evidence never gets two confirmations.
    guard = SystemicShockGuard(config)
    alternating = []
    for index, level in enumerate(["normal", "caution", "normal", "caution", "normal"]):
        value = stressed_regime(level).model_copy(
            update={"as_of": minute.replace(minute=minute.minute + index)}
        )
        alternating.append(guard.evaluate(value).state)
    assert set(alternating) == {ShockState.NORMAL}


def test_ordered_recovery_from_halt_to_normal() -> None:
    config = RegimeConfig(confirmation_steps=1, minimum_dwell_steps=1)
    guard = SystemicShockGuard(config)
    minute = base_regime().as_of
    states = []
    for index, level in enumerate(
        ["normal", "caution", "defensive", "halt", "defensive", "caution", "normal"]
    ):
        value = stressed_regime(level).model_copy(
            update={"as_of": minute.replace(minute=minute.minute + index)}
        )
        states.append(guard.evaluate(value).state)
    assert states == [
        ShockState.NORMAL,
        ShockState.CAUTION,
        ShockState.DEFENSIVE,
        ShockState.HALT,
        ShockState.DEFENSIVE,
        ShockState.CAUTION,
        ShockState.NORMAL,
    ]


def test_checkpoint_restore_preserves_transition_state() -> None:
    config = RegimeConfig(confirmation_steps=2)
    first = SystemicShockGuard(config)
    minute = base_regime().as_of
    first.evaluate(stressed_regime("normal"))
    first.evaluate(stressed_regime("caution").model_copy(update={"as_of": minute.replace(minute=minute.minute + 1)}))
    checkpoint = first.checkpoint()
    resumed = SystemicShockGuard(config)
    resumed.restore(checkpoint)
    next_value = stressed_regime("caution").model_copy(update={"as_of": minute.replace(minute=minute.minute + 2)})

    assert first.evaluate(next_value) == resumed.evaluate(next_value)


def test_risk_overlay_is_monotonic_and_halt_allows_close() -> None:
    halt = SystemicShockGuard().evaluate(stressed_regime("halt"))
    overlay = ShockRiskOverlay()

    opened = overlay.apply(
        Decimal("100"),
        action=RiskAction.OPEN_LONG,
        shock=halt,
        enforcement_enabled=True,
    )
    closed = overlay.apply(
        Decimal("100"),
        action=RiskAction.CLOSE,
        shock=halt,
        enforcement_enabled=True,
    )
    shadow = overlay.apply(
        Decimal("100"),
        action=RiskAction.OPEN_LONG,
        shock=halt,
        enforcement_enabled=False,
    )

    assert opened.overlaid_approved_notional == 0
    assert closed.overlaid_approved_notional == Decimal("100")
    assert shadow.overlaid_approved_notional == Decimal("100")


async def test_both_venues_agree_and_disagreement_are_distinguished() -> None:
    market = make_market(return_fn=synchronized_crash)
    as_of = market[Symbol.BTC_USDT][-1].close_time
    same = {
        ExchangeVenue.BINANCE: {Symbol.BTC_USDT: tuple(market[Symbol.BTC_USDT])},
        ExchangeVenue.BYBIT: {Symbol.BTC_USDT: tuple(market[Symbol.BTC_USDT])},
    }
    changed = market[Symbol.BTC_USDT][-1].model_copy(
        update={"open": Decimal("120"), "high": Decimal("121"), "low": Decimal("119"), "close": Decimal("120")}
    )
    disagree_values = list(market[Symbol.BTC_USDT])
    disagree_values[-1] = changed
    disagree = {
        ExchangeVenue.BINANCE: {Symbol.BTC_USDT: tuple(market[Symbol.BTC_USDT])},
        ExchangeVenue.BYBIT: {Symbol.BTC_USDT: tuple(disagree_values)},
    }
    agreed_snapshot = await HistoricalCrossExchangeObserver(same).snapshot(
        Symbol.BTC_USDT, as_of=as_of
    )
    disagree_snapshot = await HistoricalCrossExchangeObserver(disagree).snapshot(
        Symbol.BTC_USDT, as_of=as_of
    )
    engine = MarketRegimeEngine()
    agreed = engine.calculate(
        market, as_of=as_of, cross_exchange={Symbol.BTC_USDT: agreed_snapshot}
    )
    divergent = engine.calculate(
        market, as_of=as_of, cross_exchange={Symbol.BTC_USDT: disagree_snapshot}
    )

    assert agreed.cross_exchange_score == pytest.approx(1.0)
    assert divergent.cross_exchange_score is not None
    assert divergent.cross_exchange_score < agreed.cross_exchange_score


async def test_missing_venue_is_degraded_not_normal_liquidity() -> None:
    market = make_market()
    as_of = market[Symbol.BTC_USDT][-1].close_time
    only_binance = {
        ExchangeVenue.BINANCE: {Symbol.BTC_USDT: tuple(market[Symbol.BTC_USDT])}
    }
    cross = await HistoricalCrossExchangeObserver(only_binance).snapshot(
        Symbol.BTC_USDT, as_of=as_of
    )
    value = MarketRegimeEngine().calculate(
        market, as_of=as_of, cross_exchange={Symbol.BTC_USDT: cross}
    )

    assert value.availability["cross_exchange"].value == "DEGRADED"
    assert value.liquidity_score is None
