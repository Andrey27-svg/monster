"""Explicit Decimal domains; no global epsilon and no float arithmetic."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
from enum import StrEnum
from typing import Sequence

from monster.financial.instrument_metadata import InstrumentQuantityMetadata


DECIMAL_POLICY_VERSION = "financial-decimal-policy-v1.0.0"
ACCOUNTING_QUANTITY_QUANTUM = Decimal("1E-18")
PRICE_QUANTUM = Decimal("1E-18")
MONEY_STORAGE_QUANTUM = Decimal("1E-18")
RUB_MINOR_UNIT = Decimal("0.01")
ZERO = Decimal("0")


class QuantityNormalizationClass(StrEnum):
    EXACT_ZERO = "EXACT_ZERO"
    VALID_QUANTIZED_ZERO = "VALID_QUANTIZED_ZERO"
    VALID_POSITIVE_REMAINDER = "VALID_POSITIVE_REMAINDER"
    INVALID_NEGATIVE_REMAINDER = "INVALID_NEGATIVE_REMAINDER"
    INVALID_OFF_STEP_QUANTITY = "INVALID_OFF_STEP_QUANTITY"
    UNKNOWN_METADATA = "UNKNOWN_METADATA"


@dataclass(frozen=True)
class QuantityNormalizationResult:
    normalized_quantity: Decimal | None
    residual: Decimal
    classification: QuantityNormalizationClass
    reason: str
    accounting_quantum: Decimal
    quantity_step: Decimal | None
    rounding_error_bound: Decimal
    collapse_bound: Decimal | None
    money_delta_rub: Decimal | None

    @property
    def valid(self) -> bool:
        return self.classification in {
            QuantityNormalizationClass.EXACT_ZERO,
            QuantityNormalizationClass.VALID_QUANTIZED_ZERO,
            QuantityNormalizationClass.VALID_POSITIVE_REMAINDER,
        }


def canonical_zero(value: Decimal) -> Decimal:
    """Return lexical Decimal(0) for a numerically exact zero."""

    return ZERO if value == ZERO else value


def normalize_accounting_quantity(value: Decimal) -> Decimal:
    """Floor a non-negative Paper accounting quantity to NUMERIC(38,18).

    ROUND_DOWN is conservation-safe for a sell quantity: it can never create an
    oversell.  Negative input is rejected rather than collapsed.
    """

    if value < ZERO:
        raise ValueError("quantity must not be negative")
    return canonical_zero(value.quantize(ACCOUNTING_QUANTITY_QUANTUM, rounding=ROUND_DOWN))


def require_accounting_quantity(value: Decimal) -> Decimal:
    """Reject a negative or off-NUMERIC(38,18) execution quantity."""

    if value < ZERO:
        raise ValueError("quantity must not be negative")
    if not _on_quantum(value, ACCOUNTING_QUANTITY_QUANTUM):
        raise ValueError("quantity is off the NUMERIC(38,18) accounting quantum")
    return canonical_zero(value)


def _on_quantum(value: Decimal, quantum: Decimal) -> bool:
    return value == value.quantize(quantum)


def validate_instrument_quantity(
    value: Decimal,
    metadata: InstrumentQuantityMetadata | None,
) -> QuantityNormalizationResult:
    """Validate an exchange-bound quantity against the venue LOT_SIZE step."""

    if metadata is None:
        return QuantityNormalizationResult(
            None, value, QuantityNormalizationClass.UNKNOWN_METADATA,
            "instrument quantity metadata is unavailable", ACCOUNTING_QUANTITY_QUANTUM,
            None, ZERO, None, None,
        )
    if value < ZERO:
        classification = QuantityNormalizationClass.INVALID_NEGATIVE_REMAINDER
        reason = "negative exchange quantity is invalid"
    elif value == ZERO:
        classification = QuantityNormalizationClass.EXACT_ZERO
        reason = "quantity is exact zero"
    elif value % metadata.quantity_step != ZERO:
        classification = QuantityNormalizationClass.INVALID_OFF_STEP_QUANTITY
        reason = "quantity is not an integer multiple of instrument LOT_SIZE step"
    else:
        classification = QuantityNormalizationClass.VALID_POSITIVE_REMAINDER
        reason = "positive quantity is on the instrument LOT_SIZE step"
    return QuantityNormalizationResult(
        canonical_zero(value), value, classification, reason,
        ACCOUNTING_QUANTITY_QUANTUM, metadata.quantity_step, ZERO,
        metadata.quantity_step / Decimal("2"), None,
    )


def normalize_remaining_quantity(
    *,
    entry_quantity: Decimal,
    exit_quantities: Sequence[Decimal],
    metadata: InstrumentQuantityMetadata | None,
    full_close_expected: bool,
    reference_price_usdt: Decimal | None = None,
    rub_per_usdt: Decimal | None = None,
) -> QuantityNormalizationResult:
    """Classify a stored entry-minus-exits residual with a proven error bound.

    Each independently persisted NUMERIC(38,18) term can differ from its exact
    pre-storage value by at most half one storage quantum.  Therefore the
    conservation error bound for one entry and N exits is ``(N+1)*q/2``.  A
    close residual is collapsible only when it is inside both that bound and
    half the instrument LOT_SIZE step, and its RUB value is below half a kopeck.
    """

    exits = tuple(exit_quantities)
    residual = entry_quantity - sum(exits, ZERO)
    rounding_bound = (
        ACCOUNTING_QUANTITY_QUANTUM
        * Decimal(len(exits) + 1)
        / Decimal("2")
    )
    if metadata is None:
        return QuantityNormalizationResult(
            None, residual, QuantityNormalizationClass.UNKNOWN_METADATA,
            "instrument metadata is required for residual classification",
            ACCOUNTING_QUANTITY_QUANTUM, None, rounding_bound, None, None,
        )
    values = (entry_quantity, *exits)
    if any(not _on_quantum(value, ACCOUNTING_QUANTITY_QUANTUM) for value in values):
        return QuantityNormalizationResult(
            None, residual, QuantityNormalizationClass.INVALID_OFF_STEP_QUANTITY,
            "stored quantity is off the NUMERIC(38,18) accounting quantum",
            ACCOUNTING_QUANTITY_QUANTUM, metadata.quantity_step, rounding_bound,
            min(rounding_bound, metadata.quantity_step / Decimal("2")), None,
        )
    collapse_bound = min(rounding_bound, metadata.quantity_step / Decimal("2"))
    money_delta = None
    if reference_price_usdt is not None and rub_per_usdt is not None:
        money_delta = abs(residual) * reference_price_usdt * rub_per_usdt
    if residual == ZERO:
        return QuantityNormalizationResult(
            ZERO, ZERO, QuantityNormalizationClass.EXACT_ZERO,
            "entry quantity equals the sum of exits exactly",
            ACCOUNTING_QUANTITY_QUANTUM, metadata.quantity_step, rounding_bound,
            collapse_bound, money_delta or ZERO,
        )
    money_safe = money_delta is not None and money_delta <= RUB_MINOR_UNIT / Decimal("2")
    if full_close_expected and abs(residual) <= collapse_bound and money_safe:
        return QuantityNormalizationResult(
            ZERO, residual, QuantityNormalizationClass.VALID_QUANTIZED_ZERO,
            "residual is within the proven storage-rounding bound, instrument half-step, and half-kopeck bound",
            ACCOUNTING_QUANTITY_QUANTUM, metadata.quantity_step, rounding_bound,
            collapse_bound, money_delta,
        )
    if residual > ZERO:
        return QuantityNormalizationResult(
            residual, residual, QuantityNormalizationClass.VALID_POSITIVE_REMAINDER,
            "positive remainder is material or the position is not proven fully closed",
            ACCOUNTING_QUANTITY_QUANTUM, metadata.quantity_step, rounding_bound,
            collapse_bound, money_delta,
        )
    return QuantityNormalizationResult(
        None, residual, QuantityNormalizationClass.INVALID_NEGATIVE_REMAINDER,
        "negative remainder exceeds a proven quantization boundary or lacks money proof",
        ACCOUNTING_QUANTITY_QUANTUM, metadata.quantity_step, rounding_bound,
        collapse_bound, money_delta,
    )
