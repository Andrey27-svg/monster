from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from monster.decision.policy import BaselineDecisionPolicy
from monster.forward.live import ForwardEntrySnapshotFactory
from monster.intelligence.models import SourceHealthState
from monster.paper.models import PaperAction, PaperFill
from monster.risk.models import ReservationStatus, RiskDecisionStatus
from tests.decision.helpers import NOW, make_context, make_long_snapshot


class Decisions:
    def __init__(self, decision): self.decision = decision
    async def get(self, account_id, decision_id):
        assert account_id == "default" and decision_id == self.decision.decision_id
        return SimpleNamespace(decision=self.decision, created_at=self.decision.as_of, execution_status="EXECUTED")


class Risks:
    async def get_by_intent(self, account_id, intent_id):
        return SimpleNamespace(
            intent_id=intent_id, risk_decision_id="risk-1", thesis_id="thesis",
            status=RiskDecisionStatus.APPROVED, reservation_status=ReservationStatus.EXECUTED,
            policy_version="risk-v1", approved_notional_rub=Decimal("100"),
        )


class Intelligence:
    def __init__(self, state=SourceHealthState.HEALTHY, health_offset=timedelta(0)):
        self.state = state
        self.health_offset = health_offset
        self.calls = []

    async def snapshot(self, *, as_of, mode):
        self.calls.append((as_of, mode))
        event = SimpleNamespace(
            event_id="known-before-entry", affected_symbols=("SOL/USDT",),
            affected_scope=SimpleNamespace(value="ASSET"),
        )
        claim = SimpleNamespace(claim_id="claim-before-entry")
        health = SimpleNamespace(
            source_id="source-1", state=self.state, checked_at=as_of + self.health_offset,
            last_successful_poll=as_of if self.state is SourceHealthState.HEALTHY else None,
        )
        return SimpleNamespace(
            fingerprint="e" * 64, events=(event,), claims=(claim,), source_health=(health,)
        )


class FailedIntelligence:
    async def snapshot(self, *, as_of, mode):
        raise RuntimeError("source database unavailable")


def open_fill(decision):
    return PaperFill(
        transaction_id="open-tx", command_id=decision.decision_id, account_id="default",
        position_id="position-1", timestamp=NOW + timedelta(seconds=1),
        action=PaperAction.OPEN_LONG, symbol=decision.symbol,
        market_price_usdt=Decimal("100"), execution_price_usdt=Decimal("100"),
        rub_per_usdt=Decimal("80"), requested_notional_rub=Decimal("100"),
        spread_cost_rub=Decimal("0.05"), slippage_cost_rub=Decimal("0.05"),
        fee_rub=Decimal("0.1"), quantity=Decimal("0.0125"), balance_before=Decimal("1000"),
        balance_after=Decimal("899.9"), realized_pnl_rub=Decimal("0"),
        execution_data_source="binance_orderbook",
    )


@pytest.mark.asyncio
async def test_entry_snapshot_uses_exact_decision_as_of_for_live_intelligence():
    decision = BaselineDecisionPolicy().decide(make_context())
    intelligence = Intelligence()
    factory = ForwardEntrySnapshotFactory(
        Decisions(decision), Risks(), component_fingerprints={"all": "a" * 64},
        intelligence=intelligence, clock=lambda: NOW + timedelta(seconds=2),
    )
    candidate, value = await factory.candidate(open_fill(decision), environment="development")
    assert value is not None and value.as_of == decision.as_of
    assert value.feature_snapshot == decision.input_snapshot.feature_snapshot.model_dump(mode="json")
    assert value.known_event_ids == ("known-before-entry",)
    assert value.relevant_event_ids == ("known-before-entry",)
    assert intelligence.calls[0][0] == decision.as_of
    assert candidate.decision_execution_status == "EXECUTED"


@pytest.mark.asyncio
async def test_degraded_source_is_preserved_not_treated_as_no_event():
    decision = BaselineDecisionPolicy().decide(make_context())
    factory = ForwardEntrySnapshotFactory(
        Decisions(decision), Risks(), component_fingerprints={"all": "a" * 64},
        intelligence=Intelligence(SourceHealthState.DEGRADED),
    )
    _, value = await factory.candidate(open_fill(decision), environment="development", observed_at=NOW + timedelta(seconds=2))
    assert value.source_coverage_state == "DEGRADED"
    assert value.source_coverage[0].state == "DEGRADED"


@pytest.mark.asyncio
async def test_post_entry_health_is_not_back_projected_during_recovery():
    decision = BaselineDecisionPolicy().decide(make_context())
    factory = ForwardEntrySnapshotFactory(
        Decisions(decision), Risks(), component_fingerprints={"all": "a" * 64},
        intelligence=Intelligence(health_offset=timedelta(hours=1)),
    )
    _, value = await factory.candidate(
        open_fill(decision), environment="development", observed_at=NOW + timedelta(hours=2)
    )
    assert value.source_coverage_state == "UNAVAILABLE"
    assert value.source_coverage == ()


@pytest.mark.asyncio
async def test_intelligence_failure_degrades_coverage_but_does_not_drop_candidate():
    decision = BaselineDecisionPolicy().decide(make_context())
    factory = ForwardEntrySnapshotFactory(
        Decisions(decision), Risks(), component_fingerprints={"all": "a" * 64},
        intelligence=FailedIntelligence(),
    )
    candidate_value, value = await factory.candidate(
        open_fill(decision), environment="development", observed_at=NOW + timedelta(seconds=2)
    )
    assert candidate_value.trade_id == "position-1"
    assert value is not None and value.source_coverage_state == "UNAVAILABLE"
    assert "INTELLIGENCE_UNAVAILABLE:RuntimeError" in value.data_quality["issues"]


@pytest.mark.asyncio
async def test_changing_future_feature_snapshot_does_not_change_historical_entry_snapshot():
    decision = BaselineDecisionPolicy().decide(make_context())
    factory = ForwardEntrySnapshotFactory(
        Decisions(decision), Risks(), component_fingerprints={"all": "a" * 64}
    )
    fill = open_fill(decision)
    _, first = await factory.candidate(fill, environment="development", observed_at=NOW + timedelta(seconds=2))
    future = make_long_snapshot(price=999.0).model_copy(update={"timestamp": NOW + timedelta(hours=1)})
    assert future.features.market_structure.current_close == 999.0
    _, second = await factory.candidate(fill, environment="development", observed_at=NOW + timedelta(seconds=3))
    assert first.fingerprint == second.fingerprint
    assert first.feature_snapshot == second.feature_snapshot
