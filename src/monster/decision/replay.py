from __future__ import annotations

from collections.abc import Awaitable, Callable
from decimal import Decimal

from monster.decision.metrics import calculate_decision_performance
from monster.decision.models import (
    DecisionContext,
    DecisionExecutionResult,
    DecisionPosition,
    DecisionReplayResult,
)
from monster.decision.policy import BaselineDecisionPolicy
from monster.decision.repository import DecisionRepository, InMemoryDecisionRepository
from monster.decision.service import DecisionExecutionService
from monster.paper.models import PaperAction, PositionStatus
from monster.replay.models import ReplayStep
from monster.replay.session import ReplaySession
from monster.risk.exposure import ReplayRiskPortfolioProvider
from monster.risk.policy import RiskPolicy
from monster.risk.service import (
    InMemoryRiskRepository,
    RiskControlledPaperService,
    RiskRepository,
    RiskService,
)


class DecisionReplayRunner:
    def __init__(
        self,
        replay: ReplaySession,
        execution: DecisionExecutionService,
        decisions: DecisionRepository,
    ) -> None:
        self.replay = replay
        self.execution = execution
        self.decisions = decisions

    @classmethod
    async def create(
        cls,
        replay: ReplaySession,
        *,
        decision_policy: BaselineDecisionPolicy,
        risk_policy: RiskPolicy,
        decision_repository: DecisionRepository | None = None,
        risk_repository: RiskRepository | None = None,
        requested_open_notional_rub: Decimal = Decimal("100"),
    ) -> "DecisionReplayRunner":
        decisions = decision_repository or InMemoryDecisionRepository()
        risk = RiskService(
            ReplayRiskPortfolioProvider(replay),
            risk_repository or InMemoryRiskRepository(),
            risk_policy,
            time_provider=lambda: replay.current_time,
        )
        await risk.initialize()
        execution = DecisionExecutionService(
            decision_policy,
            decisions,
            risk,
            RiskControlledPaperService(risk, replay, replay.repository),
            replay,
            account_id=replay.replay_session_id,
            requested_open_notional_rub=requested_open_notional_rub,
            rub_per_usdt=replay.config.rub_per_usdt,
        )
        return cls(replay, execution, decisions)

    async def run(
        self,
        *,
        step_hook: Callable[[ReplayStep], Awaitable[None]] | None = None,
    ) -> DecisionReplayResult:
        while not self.replay.engine.clock.finished:
            step = await self.replay.advance(persist=False, finalize=False)
            await self.process_step(step)
            if step_hook is not None:
                await step_hook(step)
        await self.replay.complete()
        replay_result = await self.replay.result()
        records = await self.decisions.list_decisions(self.replay.replay_session_id)
        fills = await self.replay.repository.list_fills()
        report = calculate_decision_performance(
            decision_version=self.execution.policy.config.version,
            records=records,
            fills=fills,
            replay_metrics=replay_result.metrics,
            config=self.replay.config,
            dataset=self.replay.dataset,
        )
        return DecisionReplayResult(replay=replay_result, performance=report)

    async def run_streaming(
        self,
        *,
        step_hook: Callable[
            [ReplayStep, tuple[DecisionExecutionResult, ...]], Awaitable[None]
        ]
        | None = None,
    ) -> None:
        """Run without materializing full decision/fill audit for reporting."""
        while not self.replay.engine.clock.finished:
            step = await self.replay.advance(persist=False, finalize=False)
            outcomes = await self.process_step(step)
            if step_hook is not None:
                await step_hook(step, outcomes)
        await self.replay.complete()

    async def process_step(
        self, step: ReplayStep
    ) -> tuple[DecisionExecutionResult, ...]:
        features_by_symbol = {item.symbol: item for item in step.features}
        scans_by_symbol = {item.symbol: item for item in step.scanner}
        outcomes = []
        for symbol in self.replay.config.symbols:
            snapshot = features_by_symbol[symbol]
            scan = scans_by_symbol[symbol]
            position = await self._position(symbol, step)
            thesis = (
                await self.decisions.get_thesis(
                    self.replay.replay_session_id, position.thesis_id
                )
                if position is not None and position.thesis_id is not None
                else None
            )
            account = await self.replay.account()
            risk_status = await self.execution.risk.status()
            current_price = (
                Decimal(str(snapshot.features.market_structure.current_close))
                if snapshot.features is not None
                else self.replay.current_price(symbol)
            )
            outcome = await self.execution.process(
                DecisionContext(
                    symbol=symbol,
                    as_of=step.current_time,
                    current_price=current_price,
                    feature_snapshot=snapshot,
                    scan_result=scan,
                    position=position,
                    thesis=thesis,
                    account_equity_rub=account.equity,
                    risk_policy_state=risk_status.policy_state,
                    market_is_fresh=snapshot.data_quality.is_fresh,
                    market_age_seconds=snapshot.data_quality.age_seconds,
                    freshness_issues=snapshot.data_quality.issues,
                    evaluation_end=self.replay.engine.clock.finished,
                )
            )
            if (
                outcome.duplicate
                and outcome.fill is None
                and outcome.audit_record is not None
                and outcome.audit_record.paper_transaction_id is not None
            ):
                outcome = outcome.model_copy(
                    update={
                        "fill": await self.replay.fill_for_decision(
                            outcome.decision.decision_id
                        )
                    }
                )
            outcomes.append(outcome)
        return tuple(outcomes)

    async def _position(self, symbol, step: ReplayStep) -> DecisionPosition | None:
        positions = [
            position
            for position in await self.replay.positions()
            if position.status is PositionStatus.OPEN and position.symbol is symbol
        ]
        if not positions:
            return None
        position = positions[0]
        price = self.replay.current_price(symbol)
        fills = await self.replay.repository.list_fills()
        partial_taken = any(
            fill.position_id == position.position_id
            and fill.action is PaperAction.PARTIAL_CLOSE
            and fill.filled_quantity is not None
            and fill.filled_quantity > Decimal("0")
            for fill in fills
        )
        return DecisionPosition(
            position_id=position.position_id,
            thesis_id=position.thesis_id,
            symbol=position.symbol,
            opened_at=position.opened_at,
            entry_price=position.average_entry_price,
            quantity=position.quantity,
            current_notional_rub=(
                price * position.quantity * self.replay.config.rub_per_usdt
            ),
            unrealized_pnl_rub=(
                (price - position.average_entry_price)
                * position.quantity
                * self.replay.config.rub_per_usdt
            ),
            age=step.current_time - position.opened_at,
            partial_exit_taken=partial_taken,
        )
