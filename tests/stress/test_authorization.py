from __future__ import annotations

from decimal import Decimal

import pytest

from monster.risk.service import RiskAuthorizationError
from monster.stress.executor import NOW, _forged_fill, _portfolio, _request, _risk_service


async def test_same_intent_with_changed_payload_is_rejected() -> None:
    service = await _risk_service(_portfolio())
    await service.reserve(_request(intent_id="stable", requested="10"), paper_command_id="one")

    with pytest.raises(RiskAuthorizationError, match="different risk request"):
        await service.reserve(
            _request(intent_id="stable", requested="11"), paper_command_id="two"
        )


async def test_execution_above_approval_is_rejected_before_finalize() -> None:
    service = await _risk_service(_portfolio())
    reservation = await service.reserve(
        _request(intent_id="ceiling", requested="10"), paper_command_id="ceiling"
    )

    with pytest.raises(RiskAuthorizationError, match="exceeds approved"):
        await service.repository.finalize(
            reservation.decision.risk_decision_id,
            _forged_fill(notional="11", command="ceiling"),
            now=NOW,
        )


async def test_released_approval_cannot_be_finalized_or_double_released() -> None:
    service = await _risk_service(_portfolio())
    reservation = await service.reserve(
        _request(intent_id="cancelled", requested="10"), paper_command_id="cancelled"
    )
    first = await service.repository.release(
        reservation.decision.risk_decision_id, "cancel", now=NOW
    )
    second = await service.repository.release(
        reservation.decision.risk_decision_id, "retry", now=NOW
    )

    assert second == first
    with pytest.raises(RiskAuthorizationError, match="RESERVED state"):
        await service.repository.finalize(
            reservation.decision.risk_decision_id,
            _forged_fill(notional="10", command="cancelled"),
            now=NOW,
        )
