from datetime import UTC, datetime
from decimal import Decimal

import pytest

from monster.market.models import Symbol
from monster.paper.models import OpenPaperOrder
from monster.paper.repository import InMemoryPaperRepository
from monster.risk.models import RiskPortfolioSnapshot
from monster.risk.service import InMemoryRiskRepository
from monster.runtime.models import ReconciliationStatus
from monster.runtime.reconciliation import ReconciliationEngine
from monster.runtime.repository import InMemoryRuntimeRepository
from tests.paper.helpers import make_exchange
from tests.risk.helpers import liberal_policy, make_request


NOW = datetime(2026, 8, 11, 12, 0, tzinfo=UTC)


def portfolio() -> RiskPortfolioSnapshot:
    return RiskPortfolioSnapshot(
        account_id="default", as_of=NOW, account_updated_at=NOW,
        equity=Decimal("1000"), cash=Decimal("1000"), realized_pnl=Decimal("0"),
        total_fees=Decimal("0"), daily_net_pnl=Decimal("0"), positions=(),
    )


async def reserve(risk: InMemoryRiskRepository, command: str = "cmd-1"):
    return await risk.reserve(
        make_request(intent_id="intent-recovery", symbol=Symbol.SOL_USDT),
        portfolio(), liberal_policy(), now=NOW, paper_command_id=command,
    )


async def test_consistent_empty_financial_state() -> None:
    paper = InMemoryPaperRepository()
    await paper.ensure_account(Decimal("1000"))
    result = await ReconciliationEngine(InMemoryRuntimeRepository()).reconcile(
        paper, InMemoryRiskRepository(), session_id="session"
    )
    assert result.status is ReconciliationStatus.CONSISTENT
    assert result.invariant_failures == ()


async def test_reserved_without_fill_is_released_and_idempotent() -> None:
    paper = InMemoryPaperRepository()
    await paper.ensure_account(Decimal("1000"))
    risk = InMemoryRiskRepository()
    reserved = await reserve(risk)
    audit = InMemoryRuntimeRepository()
    engine = ReconciliationEngine(audit)
    first = await engine.reconcile(paper, risk, session_id="session")
    second = await engine.reconcile(paper, risk, session_id="session")
    assert first.status is ReconciliationStatus.RECOVERED
    assert second.status is ReconciliationStatus.CONSISTENT
    recovered = await risk.get_by_intent("default", "intent-recovery")
    assert recovered is not None and recovered.reservation_status.value == "RELEASED"
    assert len(audit.recovery_events) == 2
    assert reserved.decision.risk_decision_id == recovered.risk_decision_id


async def test_atomic_fill_is_used_to_finalize_reserved_risk() -> None:
    paper = InMemoryPaperRepository()
    exchange, _ = await make_exchange(repository=paper)
    risk = InMemoryRiskRepository()
    await reserve(risk)
    fill = await exchange.open_long(
        OpenPaperOrder(command_id="cmd-1", symbol=Symbol.SOL_USDT, notional_rub=Decimal("100"))
    )
    result = await ReconciliationEngine(InMemoryRuntimeRepository()).reconcile(
        paper, risk, session_id="session"
    )
    decision = await risk.get_by_intent("default", "intent-recovery")
    assert result.status is ReconciliationStatus.RECOVERED
    assert decision is not None
    assert decision.paper_transaction_id == fill.transaction_id
    assert decision.reservation_status.value == "EXECUTED"


async def test_corrupt_cash_chain_fails_closed() -> None:
    paper = InMemoryPaperRepository()
    await paper.ensure_account(Decimal("1000"))
    paper._account = (await paper.get_account()).model_copy(update={"cash_balance": Decimal("999")})
    result = await ReconciliationEngine(InMemoryRuntimeRepository()).reconcile(
        paper, InMemoryRiskRepository(), session_id="session"
    )
    assert result.status is ReconciliationStatus.CORRUPTED
    assert "account_cash_mismatch" in result.invariant_failures


@pytest.mark.parametrize(
    ("crash_window", "scenario", "expected"),
    [
        ("A_before_risk_reservation", "none", ReconciliationStatus.CONSISTENT),
        ("B_after_risk_reservation", "reserved", ReconciliationStatus.RECOVERED),
        ("C_after_approval_persistence", "reserved", ReconciliationStatus.RECOVERED),
        ("D_before_paper_execution", "reserved", ReconciliationStatus.RECOVERED),
        ("E_partial_execution_rollback", "reserved", ReconciliationStatus.RECOVERED),
        ("F_after_fill_persistence", "fill", ReconciliationStatus.RECOVERED),
        ("G_position_update_interruption", "missing_position", ReconciliationStatus.CORRUPTED),
        ("H_after_position_update", "fill", ReconciliationStatus.RECOVERED),
        ("I_before_audit_outcome", "executed", ReconciliationStatus.CONSISTENT),
        ("J_before_checkpoint", "executed", ReconciliationStatus.CONSISTENT),
    ],
)
async def test_named_hard_kill_windows_never_silently_validate_wrong_money(
    crash_window: str, scenario: str, expected: ReconciliationStatus
) -> None:
    paper = InMemoryPaperRepository()
    exchange, _ = await make_exchange(repository=paper)
    risk = InMemoryRiskRepository()
    fill = None
    if scenario != "none":
        reserved = await reserve(risk)
        if scenario in {"fill", "missing_position", "executed"}:
            fill = await exchange.open_long(OpenPaperOrder(
                command_id="cmd-1", symbol=Symbol.SOL_USDT,
                notional_rub=Decimal("100"),
            ))
        if scenario == "missing_position":
            paper._positions.clear()
        if scenario == "executed":
            assert fill is not None
            await risk.finalize(reserved.decision.risk_decision_id, fill, now=NOW)
    result = await ReconciliationEngine(InMemoryRuntimeRepository()).reconcile(
        paper, risk, session_id=f"session-{crash_window}"
    )
    assert result.status is expected
