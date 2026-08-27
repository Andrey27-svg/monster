from datetime import UTC, datetime
from decimal import Decimal

import pytest

from monster.financial.decimal_policy import (
    ACCOUNTING_QUANTITY_QUANTUM,
    QuantityNormalizationClass,
    canonical_zero,
    normalize_accounting_quantity,
    normalize_remaining_quantity,
    require_accounting_quantity,
    validate_instrument_quantity,
)
from monster.financial.instrument_metadata import InstrumentQuantityMetadata, metadata_for
from monster.market.models import Symbol
from monster.paper.execution import ExecutionCostModel, FixedRubUsdtConverter
from monster.paper.models import PositionState, PositionStatus, PriceQuote


NOW = datetime(2026, 8, 21, tzinfo=UTC)


def metadata(step: str = "0.001") -> InstrumentQuantityMetadata:
    return InstrumentQuantityMetadata(
        symbol=Symbol.SOL_USDT,
        venue="BINANCE",
        market_type="SPOT",
        quantity_step=Decimal(step),
        min_quantity=Decimal(step),
        min_notional_quote=Decimal("5"),
        base_precision=8,
    )


def remaining(entry: str, exits: tuple[str, ...], *, step="0.001", full=True):
    return normalize_remaining_quantity(
        entry_quantity=Decimal(entry),
        exit_quantities=tuple(Decimal(item) for item in exits),
        metadata=metadata(step),
        full_close_expected=full,
        reference_price_usdt=Decimal("100"),
        rub_per_usdt=Decimal("80"),
    )


@pytest.mark.parametrize("step", ("1", "0.1", "0.01", "0.001", "0.000001"))
def test_exact_zero_close_across_steps(step):
    value = remaining("1.000000000000000000", ("0.4", "0.6"), step=step)
    assert value.classification is QuantityNormalizationClass.EXACT_ZERO
    assert value.normalized_quantity == Decimal("0")


def test_tiny_positive_full_close_residual_is_proven_quantized_zero():
    value = remaining("1", ("0.5", "0.499999999999999999"))
    assert value.residual == Decimal("1E-18")
    assert value.classification is QuantityNormalizationClass.VALID_QUANTIZED_ZERO


def test_tiny_negative_full_close_residual_is_proven_quantized_zero():
    value = remaining("1", ("0.5", "0.500000000000000001"))
    assert value.residual == Decimal("-1E-18")
    assert value.classification is QuantityNormalizationClass.VALID_QUANTIZED_ZERO


@pytest.mark.parametrize("residual", ("0.0005", "-0.0005", "0.001", "-0.001", "-0.01"))
def test_half_step_and_larger_are_never_hidden_by_instrument_tolerance(residual):
    exit_quantity = Decimal("1") - Decimal(residual)
    value = remaining("1", (str(exit_quantity),), step="0.001")
    assert value.classification is (
        QuantityNormalizationClass.VALID_POSITIVE_REMAINDER
        if Decimal(residual) > 0
        else QuantityNormalizationClass.INVALID_NEGATIVE_REMAINDER
    )
    assert value.classification is not QuantityNormalizationClass.VALID_QUANTIZED_ZERO


def test_material_oversell_is_rejected():
    value = remaining("1.000", ("1.010",), step="0.001")
    assert value.residual == Decimal("-0.010")
    assert value.classification is QuantityNormalizationClass.INVALID_NEGATIVE_REMAINDER


def test_positive_remainder_for_partial_position_stays_positive():
    value = remaining("1", ("0.4",), full=False)
    assert value.classification is QuantityNormalizationClass.VALID_POSITIVE_REMAINDER
    assert value.normalized_quantity == Decimal("0.6")


def test_off_accounting_quantum_is_rejected():
    value = remaining("1.0000000000000000001", ("1",))
    assert value.classification is QuantityNormalizationClass.INVALID_OFF_STEP_QUANTITY


def test_off_exchange_step_is_rejected_for_exchange_bound_quantity():
    value = validate_instrument_quantity(Decimal("1.0005"), metadata("0.001"))
    assert value.classification is QuantityNormalizationClass.INVALID_OFF_STEP_QUANTITY


def test_missing_metadata_fails_closed():
    value = normalize_remaining_quantity(
        entry_quantity=Decimal("1"), exit_quantities=(Decimal("1"),),
        metadata=None, full_close_expected=True,
        reference_price_usdt=Decimal("1"), rub_per_usdt=Decimal("1"),
    )
    assert value.classification is QuantityNormalizationClass.UNKNOWN_METADATA
    assert value.normalized_quantity is None


def test_accounting_floor_never_increases_sell_quantity():
    raw = Decimal("0.0077039267013239765")
    value = normalize_accounting_quantity(raw)
    assert value == Decimal("0.007703926701323976")
    assert value <= raw and raw - value < ACCOUNTING_QUANTITY_QUANTUM


def test_negative_accounting_quantity_is_never_collapsed():
    with pytest.raises(ValueError, match="must not be negative"):
        normalize_accounting_quantity(Decimal("-1E-18"))


def test_repository_boundary_rejects_unquantized_quantity():
    with pytest.raises(ValueError, match="off the NUMERIC"):
        require_accounting_quantity(Decimal("0.1234567890123456789"))


@pytest.mark.parametrize(
    "symbol,entry",
    (
        (Symbol.SOL_USDT, Decimal("0.015407853402647953")),
        (Symbol.BTC_USDT, Decimal("0.000018399737987731")),
    ),
)
def test_btc_sol_regression_full_close_conserves_exact_quantity(symbol, entry):
    model = ExecutionCostModel(
        fee_bps=Decimal("10"), spread_bps=Decimal("5"),
        slippage_bps=Decimal("5"),
    )
    converter = FixedRubUsdtConverter(Decimal("80"))
    quote = PriceQuote(symbol=symbol, price_usdt=Decimal("100"), as_of=NOW)
    position = PositionState(
        position_id="position", account_id="default", thesis_id=None,
        symbol=symbol, opened_at=NOW, average_entry_price=Decimal("100"),
        quantity=entry, initial_notional=Decimal("100"),
        current_notional=Decimal("100"), realized_pnl=Decimal("0"),
        fees_paid=Decimal("0"), status=PositionStatus.OPEN,
    )
    first = model.close_execution(
        command_id="half", quote=quote, position=position,
        fraction=Decimal("0.5"), converter=converter,
    )
    remainder = canonical_zero(entry - first.quantity)
    second_position = position.model_copy(update={"quantity": remainder})
    second = model.close_execution(
        command_id="rest", quote=quote, position=second_position,
        fraction=Decimal("1"), converter=converter,
    )
    assert first.quantity + second.quantity == entry
    assert canonical_zero(entry - first.quantity - second.quantity) == Decimal("0")


@pytest.mark.parametrize("fractions", (
    ("0.5",), ("0.1", "0.2", "0.3"),
    ("0.333333333333333333", "0.5"),
    tuple("0.1" for _ in range(8)),
))
def test_multiple_partial_closes_then_full_close_never_drift_negative(fractions):
    quantity = Decimal("1.234567890123456789")
    exits = []
    for fraction in map(Decimal, fractions):
        part = normalize_accounting_quantity(quantity * fraction)
        exits.append(part)
        quantity = canonical_zero(quantity - part)
        assert quantity > 0
    exits.append(quantity)
    assert sum(exits, Decimal("0")) == Decimal("1.234567890123456789")


def test_db_zero_representation_reloads_as_canonical_zero():
    assert canonical_zero(Decimal("0E-18")).as_tuple().exponent == 0


def test_current_btc_and_sol_metadata_are_explicit():
    assert metadata_for(Symbol.BTC_USDT).quantity_step == Decimal("0.00001")
    assert metadata_for(Symbol.SOL_USDT).quantity_step == Decimal("0.001")
