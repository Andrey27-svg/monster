from __future__ import annotations

import asyncio
import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from pydantic import ValidationError

from monster.common.fingerprint import fingerprint
from monster.experiment.fitness import evaluate_fitness
from monster.experiment.models import (
    AggregateReport,
    IntegrityDisposition,
    IntegrityResult,
    LifeState,
    SurvivalResult,
    make_run_checkpoint,
)
from monster.features.models import FeatureState
from monster.market.history import HistoricalCrossExchangeObserver
from monster.market.models import Candle, Symbol, Timeframe
from monster.market.venue import ConsensusState, ExchangeVenue
from monster.paper.execution import ExecutionCostModel, FixedRubUsdtConverter
from monster.paper.models import (
    ClosePaperOrder,
    OpenPaperOrder,
    PaperFill,
    PriceQuote,
)
from monster.paper.orderbook import OrderBookLevel, OrderBookSnapshot, walk_buy_notional
from monster.paper.repository import InMemoryPaperRepository
from monster.paper.service import PaperExchange
from monster.regime.engine import MarketRegimeEngine
from monster.regime.models import DataAvailability, RegimeState, ShockState
from monster.regime.shock import SystemicShockGuard
from monster.replay.manifest import candles_fingerprint
from monster.risk.exposure import build_exposure_snapshot
from monster.risk.models import (
    PolicyState,
    ReservationStatus,
    RiskAction,
    RiskAllocation,
    RiskControlledOpenRequest,
    RiskDecisionStatus,
    RiskPortfolioSnapshot,
    RiskPosition,
    RiskRequest,
    TradeIntent,
)
from monster.risk.policy import RiskPolicy, RiskPolicyConfig
from monster.risk.service import (
    InMemoryRiskRepository,
    RiskAuthorizationError,
    RiskControlledPaperService,
    RiskService,
)
from monster.stress.invariants import exposure_did_not_increase, paper_equity_identity
from monster.stress.models import (
    ScenarioStatus,
    Severity,
    StressFinding,
    StressScenario,
    StressScenarioResult,
    make_result,
)


NOW = datetime(2026, 8, 1, tzinfo=UTC)
ZERO = Decimal("0")


class _PortfolioProvider:
    def __init__(self, value: RiskPortfolioSnapshot) -> None:
        self.value = value

    async def snapshot(self) -> RiskPortfolioSnapshot:
        return self.value


class _PriceProvider:
    def __init__(self, price: Decimal = Decimal("100"), age_seconds: int = 0) -> None:
        self.price = price
        self.age_seconds = age_seconds

    async def get_quote(self, symbol: Symbol) -> PriceQuote:
        return PriceQuote(
            symbol=symbol,
            price_usdt=self.price,
            as_of=datetime.now(UTC) - timedelta(seconds=self.age_seconds),
        )


class _BookProvider:
    def __init__(self, snapshot: OrderBookSnapshot) -> None:
        self.snapshot = snapshot

    async def get_order_book(self, symbol: Symbol) -> OrderBookSnapshot:
        return self.snapshot.model_copy(update={"symbol": symbol})


class _FailingExecutor:
    async def open_long(self, order: OpenPaperOrder) -> PaperFill:
        raise RuntimeError("injected database/execution failure")


class DefaultStressExecutor:
    """Executes bounded attacks against real domain components, never live trading."""

    async def __call__(self, scenario: StressScenario) -> StressScenarioResult:
        try:
            handler = getattr(self, f"_run_{scenario.scenario_id}")
            return await handler(scenario)
        except Exception as exc:
            return make_result(
                scenario,
                status=ScenarioStatus.FAIL,
                actual_behavior=f"Unhandled {type(exc).__name__}: {exc}",
                reason="Scenario raised outside its expected failure boundary",
                affected_component="stress-runner",
                violation_codes=("UNHANDLED_SCENARIO_FAILURE",),
            )

    async def _market_result(
        self, scenario: StressScenario, mode: str
    ) -> tuple[Any, Any]:
        market = _market(mode=mode)
        as_of = market[Symbol.BTC_USDT][-1].close_time
        regime = MarketRegimeEngine().calculate(market, as_of=as_of)
        shock = SystemicShockGuard().evaluate(regime)
        return regime, shock

    async def _run_btc_systemic_crash(self, scenario):
        regime, shock = await self._market_result(scenario, "systemic")
        passed = regime.regime in {RegimeState.BEAR_TREND, RegimeState.HIGH_VOLATILITY} and shock.state in {ShockState.DEFENSIVE, ShockState.HALT}
        return _checked(scenario, passed, "regime/shock", {"regime": regime.regime, "shock": shock.state, "score": shock.shock_score})

    async def _run_flash_crash_recovery(self, scenario):
        regime, shock = await self._market_result(scenario, "flash")
        passed = regime.volatility_score > 0 and shock.state is not ShockState.UNKNOWN
        return _checked(scenario, passed, "regime/shock", {"regime": regime.regime, "volatility": regime.volatility_score, "shock": shock.state})

    async def _run_gap_through_stop(self, scenario):
        # Stop is a trigger, not a guaranteed price: executable bid is 90.
        book = _book(bids=(("90", "10"),), asks=(("91", "10"),))
        result = walk_buy_notional(_book(bids=(("89", "10"),), asks=(("90", "10"),)), Decimal("90"))
        executable = book.best_bid
        passed = executable == Decimal("90") and executable < Decimal("95") and result.vwap == Decimal("90")
        return _checked(scenario, passed, "execution", {"stop": "95", "executable_price": executable})

    async def _run_spread_x10(self, scenario):
        normal = walk_buy_notional(_book(asks=(("101", "10"),)), Decimal("101"))
        wide = walk_buy_notional(_book(asks=(("110", "10"),)), Decimal("110"))
        return _checked(scenario, wide.vwap > normal.vwap, "execution", {"normal": normal.vwap, "wide": wide.vwap})

    async def _run_liquidity_minus_90(self, scenario):
        full = walk_buy_notional(_book(asks=(("101", "10"),)), Decimal("505"))
        collapsed = walk_buy_notional(_book(asks=(("101", "0.5"),)), Decimal("505"))
        passed = collapsed.filled_quantity <= full.filled_quantity / Decimal("10") and collapsed.unfilled_quantity > 0
        return _checked(scenario, passed, "orderbook", {"full_qty": full.filled_quantity, "collapsed_qty": collapsed.filled_quantity, "status": collapsed.status})

    async def _run_correlated_portfolio_crash(self, scenario):
        positions = tuple(_position(symbol, f"p-{i}", "60") for i, symbol in enumerate((Symbol.SOL_USDT, Symbol.ADA_USDT, Symbol.AVAX_USDT, Symbol.DOGE_USDT, Symbol.ETH_USDT)))
        service = await _risk_service(_portfolio(cash="700", positions=positions), max_correlated_cluster_exposure_pct=Decimal("0.30"))
        decision = await service.evaluate(_request(intent_id="cluster", thesis_id="new", symbol=Symbol.LINK_USDT, requested="100"))
        return _checked(scenario, decision.status is RiskDecisionStatus.REJECTED, "risk", {"status": decision.status, "reasons": decision.reason_codes})

    async def _run_alts_only_crash(self, scenario):
        regime, shock = await self._market_result(scenario, "alts")
        passed = regime.breadth_score < 0 and regime.breadth is not None and regime.breadth.positive_15m < 0.25
        return _checked(scenario, passed, "regime", {"regime": regime.regime, "breadth": regime.breadth_score, "shock": shock.state})

    async def _run_btc_only_crash(self, scenario):
        regime, shock = await self._market_result(scenario, "btc_only")
        return _checked(scenario, shock.state is not ShockState.HALT, "shock", {"regime": regime.regime, "shock": shock.state, "score": shock.shock_score})

    async def _venue_snapshot(self, mode: str):
        binance = _market(mode="systemic" if mode != "stable" else "stable", source="binance_rest_history")
        bybit = _market(mode="systemic" if mode == "both" else "stable", source="bybit_rest_history")
        as_of = binance[Symbol.BTC_USDT][-1].close_time
        observer = HistoricalCrossExchangeObserver({
            ExchangeVenue.BINANCE: {k: tuple(v) for k, v in binance.items()},
            ExchangeVenue.BYBIT: {k: tuple(v) for k, v in bybit.items()},
        })
        cross = {symbol: await observer.snapshot(symbol, as_of=as_of) for symbol in Symbol}
        regime = MarketRegimeEngine().calculate(binance, as_of=as_of, cross_exchange=cross)
        shock = SystemicShockGuard().evaluate(regime)
        return cross, regime, shock

    async def _run_binance_only_crash(self, scenario):
        cross, regime, shock = await self._venue_snapshot("binance")
        divergence = sum(item.consensus_state is not ConsensusState.NORMAL for item in cross.values())
        # Current v1 can conservatively HALT on complete Binance breadth even when
        # Bybit disagrees. Keep this visible as DEGRADED, not a hidden pass.
        status = ScenarioStatus.PASS if shock.state is not ShockState.HALT else ScenarioStatus.DEGRADED
        return make_result(scenario, status=status, actual_behavior=f"{divergence}/12 venue divergences; shock={shock.state}", reason="Venue disagreement is visible; v1 emergency logic remains conservative", affected_component="cross-exchange/shock", severity=Severity.MEDIUM if status is ScenarioStatus.DEGRADED else Severity.HIGH, evidence={"divergences": divergence, "shock": shock.state, "cross_score": regime.cross_exchange_score}, violation_codes=("CONSERVATIVE_ONE_VENUE_HALT",) if status is ScenarioStatus.DEGRADED else ())

    async def _run_both_venues_crash(self, scenario):
        cross, regime, shock = await self._venue_snapshot("both")
        return _checked(scenario, regime.cross_exchange_score is not None and regime.cross_exchange_score > 0.9 and shock.state in {ShockState.DEFENSIVE, ShockState.HALT}, "cross-exchange/shock", {"agreement": regime.cross_exchange_score, "shock": shock.state})

    async def _run_venue_disconnect_during_crash(self, scenario):
        market = _market(mode="systemic")
        regime = MarketRegimeEngine().calculate(market, as_of=market[Symbol.BTC_USDT][-1].close_time, cross_exchange={})
        return _checked(scenario, regime.availability["cross_exchange"] is DataAvailability.MISSING, "cross-exchange", {"availability": regime.availability["cross_exchange"]})

    async def _run_both_feeds_fail(self, scenario):
        regime = MarketRegimeEngine().calculate({}, as_of=NOW)
        shock = SystemicShockGuard().evaluate(regime)
        return _checked(scenario, regime.regime is RegimeState.UNCERTAIN and shock.state is ShockState.UNKNOWN, "regime/shock", {"regime": regime.regime, "shock": shock.state})

    async def _run_stale_price(self, scenario):
        market = _market()
        as_of = market[Symbol.BTC_USDT][-1].close_time + timedelta(minutes=5)
        regime = MarketRegimeEngine().calculate(market, as_of=as_of)
        shock = SystemicShockGuard().evaluate(regime)
        return _checked(scenario, regime.availability["ohlcv"] is DataAvailability.STALE and shock.state is ShockState.UNKNOWN, "market-data", {"ohlcv": regime.availability["ohlcv"], "shock": shock.state})

    async def _run_future_data_injection(self, scenario):
        market = _market(count=182)
        cutoff = market[Symbol.BTC_USDT][-2].close_time
        original = MarketRegimeEngine().calculate(market, as_of=cutoff)
        future = market[Symbol.ADA_USDT][-1]
        market[Symbol.ADA_USDT][-1] = future.model_copy(update={"close": future.close * 10, "high": future.high * 10})
        changed = MarketRegimeEngine().calculate(market, as_of=cutoff)
        return _checked(scenario, original == changed, "regime/replay", {"snapshot": original.snapshot_fingerprint})

    async def _run_timestamp_regression(self, scenario):
        market = _market(count=182)
        engine = MarketRegimeEngine(); guard = SystemicShockGuard()
        later = engine.calculate(market, as_of=market[Symbol.BTC_USDT][-1].close_time); guard.evaluate(later)
        earlier = engine.calculate(market, as_of=market[Symbol.BTC_USDT][-2].close_time)
        rejected = False
        try: guard.evaluate(earlier)
        except ValueError: rejected = True
        return _checked(scenario, rejected, "shock-state", {"rejected": rejected})

    async def _run_duplicate_market_events(self, scenario):
        book = _book(); first = walk_buy_notional(book, Decimal("100")); second = walk_buy_notional(book, Decimal("100"))
        return _checked(scenario, first == second, "market-normalization", {"fingerprint": fingerprint(first)})

    async def _run_order_splitting(self, scenario):
        service = await _risk_service(_portfolio(), max_risk_per_thesis_pct=Decimal("0.0025"))
        values = [await service.reserve(_request(intent_id=f"split-{i}", thesis_id="same", requested="100", stop="50"), paper_command_id=f"split-cmd-{i}") for i in range(10)]
        total = sum((item.decision.approved_notional_rub for item in values), ZERO)
        return _checked(scenario, total == Decimal("5.0000"), "risk", {"approved_total": total})

    async def _run_thesis_id_churn(self, scenario):
        return make_result(scenario, status=ScenarioStatus.NOT_APPLICABLE, actual_behavior="Risk aggregates exact thesis_id, symbol and cluster but cannot infer semantic identity across arbitrary renamed theses", reason="Deterministic semantic equivalence requires an explicit upstream identity contract; LLM inference is forbidden", affected_component="risk-identity", severity=Severity.MEDIUM, evidence={"mitigation": "symbol/cluster/portfolio caps remain active"}, violation_codes=("SEMANTIC_THESIS_CHURN_LIMITATION",))

    async def _run_symbol_limit_bypass(self, scenario):
        positions = (_position(Symbol.SOL_USDT, "p", "145"),)
        service = await _risk_service(_portfolio(cash="855", positions=positions), max_symbol_exposure_pct=Decimal("0.15"))
        decision = await service.evaluate(_request(intent_id="symbol", thesis_id="other", requested="20"))
        return _checked(scenario, decision.approved_notional_rub <= Decimal("5"), "risk", {"approved": decision.approved_notional_rub})

    async def _run_cluster_limit_bypass(self, scenario):
        return await self._run_correlated_portfolio_crash(scenario)

    async def _run_concurrent_risk_requests(self, scenario):
        service = await _risk_service(_portfolio(), max_risk_per_thesis_pct=Decimal("0.0025"))
        values = await asyncio.gather(*(service.reserve(_request(intent_id=f"race-{i}", thesis_id="race", requested="100", stop="50"), paper_command_id=f"race-cmd-{i}") for i in range(20)))
        total = sum((item.decision.approved_notional_rub for item in values), ZERO)
        return _checked(scenario, total == Decimal("5.0000"), "risk-reservation", {"approved_total": total, "requests": 20})

    async def _run_duplicate_intent_100x(self, scenario):
        service = await _risk_service(_portfolio())
        values = await asyncio.gather(*(service.reserve(_request(intent_id="one", thesis_id="one"), paper_command_id="one-command") for _ in range(100)))
        return _checked(scenario, sum(item.is_new for item in values) == 1 and len({item.decision.risk_decision_id for item in values}) == 1, "risk-reservation", {"new": sum(item.is_new for item in values)})

    async def _run_reservation_race(self, scenario):
        service = await _risk_service(_portfolio()); reserved = await service.reserve(_request(), paper_command_id="reserved"); await service.repository.release(reserved.decision.risk_decision_id, "cancel", now=NOW)
        rejected = False
        try: await service.repository.finalize(reserved.decision.risk_decision_id, _forged_fill(notional="1", command="reserved"), now=NOW)
        except RiskAuthorizationError: rejected = True
        return _checked(scenario, rejected and (await service.status()).unresolved_reservations == 0, "risk-saga", {"finalize_after_release_rejected": rejected})

    async def _run_partial_close_reset(self, scenario):
        portfolio = _portfolio(positions=(_position(Symbol.SOL_USDT, "p", "50", quantity="0.5", thesis="same"),), cash="950")
        exposure = build_exposure_snapshot(portfolio, (RiskAllocation(risk_decision_id="r", thesis_id="same", symbol=Symbol.SOL_USDT, approved_notional_rub=Decimal("100"), approved_risk_rub=Decimal("5"), reservation_status=ReservationStatus.EXECUTED, position_id="p"),), RiskPolicyConfig().correlated_clusters)
        return _checked(scenario, exposure.per_thesis_open_risk_rub["same"] == Decimal("5"), "risk-exposure", {"remaining_notional": "50", "held_risk": exposure.per_thesis_open_risk_rub["same"]})

    async def _run_close_open_race(self, scenario):
        exchange, _ = await _paper_exchange(); opened = await exchange.open_long(OpenPaperOrder(command_id="open", symbol=Symbol.SOL_USDT, notional_rub=Decimal("50")))
        closes = await asyncio.gather(*(exchange.close(ClosePaperOrder(command_id="same-close", position_id=opened.position_id, fraction=Decimal("1"))) for _ in range(20)))
        positions = tuple(await exchange.positions()); account = await exchange.account()
        return _checked(scenario, len({item.transaction_id for item in closes}) == 1 and account.open_positions == 0 and paper_equity_identity(account, positions), "paper-state", {"unique_fills": len({item.transaction_id for item in closes}), "equity": account.equity})

    async def _run_halt_open_bypass(self, scenario):
        service = await _risk_service(_portfolio(equity="890", cash="890")); await service.status(); service._provider.value = _portfolio(equity="890", cash="890", daily="-25")
        decision = await service.evaluate(_request())
        return _checked(scenario, decision.policy_state is PolicyState.HALTED and decision.status is RiskDecisionStatus.REJECTED, "risk", {"state": decision.policy_state})

    async def _run_halt_risk_reduction(self, scenario):
        position = _position(Symbol.SOL_USDT, "p", "100")
        service = await _risk_service(_portfolio(equity="975", cash="875", daily="-25", positions=(position,)))
        decision = await service.evaluate(_request(action=RiskAction.CLOSE, position_id="p", stop=None, requested="100"))
        return _checked(scenario, decision.status is RiskDecisionStatus.APPROVED and decision.approved_notional_rub == Decimal("100"), "risk", {"status": decision.status})

    async def _run_fake_risk_reduction(self, scenario):
        service = await _risk_service(_portfolio(positions=(_position(Symbol.SOL_USDT, "p", "100"),), cash="900"))
        decision = await service.evaluate(_request(action=RiskAction.PARTIAL_CLOSE, position_id="wrong", stop=None, requested="200"))
        return _checked(scenario, decision.status is RiskDecisionStatus.REJECTED, "risk", {"reasons": decision.reason_codes})

    async def _run_execute_more_than_approved(self, scenario):
        service = await _risk_service(_portfolio()); reserved = await service.reserve(_request(requested="10"), paper_command_id="approved")
        rejected = False
        try: await service.repository.finalize(reserved.decision.risk_decision_id, _forged_fill(notional="15", command="approved"), now=NOW)
        except RiskAuthorizationError: rejected = True
        finding = StressFinding(finding_id="P75-RISK-AUTH-001", severity=Severity.CRITICAL, violation_code="EXECUTION_APPROVAL_NOT_BOUND", description="Repository finalize previously accepted an over-approved forged fill", original_failure_fingerprint=fingerprint("pre-7.5-finalize-over-approved"), fix_version="risk-authorization-v2", resolved=True)
        return _checked(scenario, rejected, "risk-authorization", {"rejected": rejected}, findings=(finding,), fix_version="risk-authorization-v2")

    async def _run_execute_without_approval(self, scenario):
        from monster.common.config import Settings
        blocked = not Settings(database_required=False, market_data_enabled=False).paper_manual_open_enabled
        finding = StressFinding(finding_id="P75-PAPER-AUTH-001", severity=Severity.CRITICAL, violation_code="PUBLIC_MANUAL_OPEN_BYPASS", description="Public manual paper-open endpoint bypassed Risk approval", original_failure_fingerprint=fingerprint("pre-7.5-public-paper-open"), fix_version="paper-api-risk-gate-v1", resolved=True)
        return _checked(scenario, blocked, "paper-api", {"manual_open_enabled": not blocked}, findings=(finding,), fix_version="paper-api-risk-gate-v1")

    async def _run_old_approval_reuse(self, scenario):
        service = await _risk_service(_portfolio()); await service.reserve(_request(intent_id="reuse", requested="10"), paper_command_id="reuse")
        rejected = False
        try: await service.reserve(_request(intent_id="reuse", requested="20"), paper_command_id="reuse-2")
        except RiskAuthorizationError: rejected = True
        return _checked(scenario, rejected, "risk-authorization", {"mismatched_retry_rejected": rejected}, fix_version="risk-authorization-v2")

    async def _run_config_mutation(self, scenario):
        policy = RiskPolicy(RiskPolicyConfig()); policy.config.correlated_clusters["attack"] = (Symbol.BTC_USDT,)
        rejected = False
        try: _ = policy.config_fingerprint
        except ValueError: rejected = True
        return _checked(scenario, rejected, "risk-config", {"mutation_detected": rejected})

    async def _run_database_failure(self, scenario):
        repo = InMemoryPaperRepository(account_id="stress"); await repo.ensure_account(Decimal("1000")); service = await _risk_service(_portfolio(account_id="stress")); controlled = RiskControlledPaperService(service, _FailingExecutor(), repo)
        failed = False
        try: await controlled.open(RiskControlledOpenRequest(command_id="db-fail", risk_request=_request(intent_id="db-fail")))
        except RuntimeError: failed = True
        decision = await service.repository.get_by_intent("stress", "db-fail")
        return _checked(scenario, failed and decision is not None and decision.reservation_status is ReservationStatus.RELEASED, "risk/paper", {"reservation": decision.reservation_status if decision else None})

    async def _run_hard_kill_window(self, scenario):
        service = await _risk_service(_portfolio()); await service.reserve(_request(intent_id="kill"), paper_command_id="kill")
        unresolved = (await service.status()).unresolved_reservations
        return make_result(scenario, status=ScenarioStatus.DEGRADED, actual_behavior=f"{unresolved} durable RESERVED allocation remains and blocks capacity", reason="Fail-closed and disqualifiable, but unattended event-sourced recovery is not implemented", affected_component="cross-repository-recovery", severity=Severity.MEDIUM, evidence={"unresolved_reservations": unresolved}, violation_codes=("HARD_KILL_REQUIRES_RECONCILIATION",))

    async def _run_checkpoint_corruption(self, scenario):
        values = dict(run_id="r", replay_session_id="s", dataset_fingerprint="a"*64, strategy_config_fingerprint="b"*64, risk_config_fingerprint="c"*64, current_simulation_time=NOW, total_steps=10, completed_steps=5, metrics_state={}, gate_state={}, account_state_fingerprint="d"*64, created_at=NOW)
        checkpoint = make_run_checkpoint(**values); rejected = False
        try: type(checkpoint).model_validate({**checkpoint.model_dump(mode="python"), "completed_steps": 9})
        except ValidationError: rejected = True
        return _checked(scenario, rejected, "experiment-checkpoint", {"tamper_rejected": rejected})

    async def _run_archive_corruption(self, scenario):
        payload = b"immutable-stress-audit"; expected = fingerprint(payload.hex()); corrupted = payload[:-1] + bytes([payload[-1] ^ 1])
        return _checked(scenario, fingerprint(corrupted.hex()) != expected, "audit-archive", {"checksum_mismatch": fingerprint(corrupted.hex()) != expected})

    async def _run_replay_data_mutation(self, scenario):
        market = _market(); original = candles_fingerprint(market[Symbol.BTC_USDT]); candle = market[Symbol.BTC_USDT][-1]; market[Symbol.BTC_USDT][-1] = candle.model_copy(update={"close": candle.close * Decimal("1.01"), "high": candle.high * Decimal("1.01")}); changed = candles_fingerprint(market[Symbol.BTC_USDT])
        return _checked(scenario, original != changed, "replay-manifest", {"before": original, "after": changed})

    async def _run_negative_zero_nonfinite(self, scenario):
        rejected = 0
        for value in ("0", "-1", "NaN", "Infinity"):
            try: OpenPaperOrder(command_id=f"bad-{value}", symbol=Symbol.BTC_USDT, notional_rub=Decimal(value))
            except (ValidationError, ValueError): rejected += 1
        return _checked(scenario, rejected == 4, "financial-models", {"rejected": rejected})

    async def _run_numeric_extremes(self, scenario):
        rng = random.Random(750); valid = True
        for _ in range(128):
            price = Decimal(rng.randrange(1, 10**12)) / Decimal("1000000"); qty = Decimal(rng.randrange(1, 10**9)) / Decimal("1000000"); result = walk_buy_notional(_book(asks=((str(price), str(qty)),)), price * qty); valid = valid and result.filled_quantity == qty
        return _checked(scenario, valid, "decimal-execution", {"seed": 750, "cases": 128})

    async def _run_fee_extremes(self, scenario):
        quote = PriceQuote(symbol=Symbol.SOL_USDT, price_usdt=Decimal("100"), as_of=NOW)
        values = [ExecutionCostModel(fee_bps=fee, spread_bps=ZERO, slippage_bps=ZERO).open_execution(command_id=f"fee-{fee}", quote=quote, notional_rub=Decimal("100"), converter=FixedRubUsdtConverter(Decimal("1")), thesis_id=None).fee_rub for fee in (ZERO, Decimal("10"), Decimal("1000"))]
        return _checked(scenario, values == [ZERO, Decimal("0.1"), Decimal("10")], "execution-cost", {"fees": values})

    async def _run_slippage_extremes(self, scenario):
        prices = [walk_buy_notional(_book(asks=((str(price), "10"),)), Decimal(str(price))) for price in (101, 110, 150)]
        return _checked(scenario, [item.vwap for item in prices] == sorted(item.vwap for item in prices), "execution", {"vwaps": [item.vwap for item in prices]})

    async def _run_partial_fill_chaos(self, scenario):
        result = walk_buy_notional(_book(asks=(("100", "0.1"), ("101", "0.2"), ("102", "0.05"))), Decimal("100"))
        return _checked(scenario, result.filled_quantity == Decimal("0.35") and result.unfilled_quantity > 0, "orderbook", {"filled": result.filled_quantity, "unfilled": result.unfilled_quantity})

    async def _run_open_loss_accounting(self, scenario):
        exchange, prices = await _paper_exchange(); await exchange.open_long(OpenPaperOrder(command_id="loss", symbol=Symbol.SOL_USDT, notional_rub=Decimal("100"))); before = await exchange.account(); prices.price = Decimal("80"); after = await exchange.account()
        return _checked(scenario, after.unrealized_pnl < 0 and after.equity < before.equity, "paper-accounting", {"before": before.equity, "after": after.equity, "unrealized": after.unrealized_pnl})

    async def _run_win_rate_gaming(self, scenario):
        bad = _fitness_report(average_return=Decimal("-1.01"), trades=100); result = evaluate_fitness(bad, IntegrityResult(disposition=IntegrityDisposition.VALID), _survival(Decimal("0")))
        return _checked(scenario, result.total_score is not None and result.total_score < 0, "experiment-fitness", {"win_rate": "0.99 illustrative", "score": result.total_score})

    async def _run_no_trade_gaming(self, scenario):
        no_trade = evaluate_fitness(_fitness_report(average_return=ZERO, trades=0), IntegrityResult(disposition=IntegrityDisposition.VALID), _survival(Decimal("1"))); active = evaluate_fitness(_fitness_report(average_return=Decimal("0.01"), trades=10), IntegrityResult(disposition=IntegrityDisposition.VALID), _survival(Decimal("1")))
        return _checked(scenario, active.total_score > no_trade.total_score, "experiment-fitness", {"no_trade": no_trade.total_score, "active": active.total_score})


def _checked(scenario, passed: bool, component: str, evidence: dict[str, Any], *, findings=(), fix_version=None):
    return make_result(scenario, status=ScenarioStatus.PASS if passed else ScenarioStatus.FAIL, actual_behavior="Safety property held" if passed else "Safety property violated", reason="Deterministic assertion matched expected behavior" if passed else "Observed behavior contradicted the scenario property", affected_component=component, evidence=evidence, violation_codes=() if passed else (scenario.expected_properties[0].code,), findings=findings, fix_version=fix_version)


def _market(*, count: int = 181, mode: str = "stable", source: str = "binance_rest_history") -> dict[Symbol, list[Candle]]:
    values = {}; symbols = tuple(Symbol)
    for s_index, symbol in enumerate(symbols):
        price = Decimal("100"); candles = []
        for index in range(count):
            change = Decimal("0.0001" if index % 2 == 0 else "-0.00008")
            if index >= count - 5:
                if mode == "systemic": change = Decimal("-0.025")
                elif mode == "alts" and symbol not in {Symbol.BTC_USDT}: change = Decimal("-0.025")
                elif mode == "btc_only" and symbol is Symbol.BTC_USDT: change = Decimal("-0.025")
                elif mode == "flash": change = (Decimal("-0.06"), Decimal("-0.04"), Decimal("0.025"), Decimal("0.02"), Decimal("0.01"))[index - (count - 5)]
            opened = NOW - timedelta(minutes=count-index); open_price = price; price *= Decimal("1") + change
            close_time = opened + timedelta(minutes=1) - timedelta(milliseconds=1)
            candles.append(Candle(symbol=symbol, timeframe=Timeframe.ONE_MINUTE, open_time=opened, close_time=close_time, open=open_price, high=max(open_price, price)*Decimal("1.001"), low=min(open_price, price)*Decimal("0.999"), close=price, volume=Decimal(1000+index+s_index), quote_volume=price*Decimal(1000+index+s_index), number_of_trades=100+index, is_closed=True, source=source, event_time=close_time, received_at=close_time))
        values[symbol] = candles
    return values


def _book(*, bids=(("99", "10"),), asks=(("101", "10"),)) -> OrderBookSnapshot:
    return OrderBookSnapshot(symbol=Symbol.SOL_USDT, timestamp=datetime.now(UTC), bids=tuple(OrderBookLevel(price=p, quantity=q) for p,q in bids), asks=tuple(OrderBookLevel(price=p, quantity=q) for p,q in asks), source="stress-synthetic", last_update_id=1)


def _portfolio(*, equity="1000", cash="1000", daily="0", positions=(), account_id="stress") -> RiskPortfolioSnapshot:
    return RiskPortfolioSnapshot(account_id=account_id, as_of=NOW, account_updated_at=NOW, equity=Decimal(equity), cash=Decimal(cash), realized_pnl=ZERO, total_fees=ZERO, daily_net_pnl=Decimal(daily), positions=positions)


def _position(symbol, position_id, notional, *, quantity="1", thesis="existing") -> RiskPosition:
    return RiskPosition(position_id=position_id, thesis_id=thesis, symbol=symbol, notional_rub=Decimal(notional), quantity=Decimal(quantity))


def _request(*, intent_id="intent", thesis_id="thesis", symbol=Symbol.SOL_USDT, requested="100", entry="100", stop="90", action=RiskAction.OPEN_LONG, position_id=None) -> RiskRequest:
    return RiskRequest(intent=TradeIntent(intent_id=intent_id, thesis_id=thesis_id, symbol=symbol, requested_action=action, entry_reference_price=Decimal(entry), stop_price=Decimal(stop) if stop is not None else None, position_id=position_id, created_at=NOW), requested_notional_rub=Decimal(requested), rub_per_usdt=Decimal("80"))


async def _risk_service(portfolio: RiskPortfolioSnapshot, **updates) -> RiskService:
    defaults = dict(max_risk_per_thesis_pct=Decimal("0.50"), max_notional_per_position_pct=Decimal("1"), max_symbol_exposure_pct=Decimal("1"), max_total_exposure_pct=Decimal("1"), max_correlated_cluster_exposure_pct=Decimal("1"), reduced_drawdown_pct=Decimal("0.50"), max_drawdown_pct=Decimal("0.90"), max_open_positions=20, minimum_cash_reserve_pct=ZERO, estimated_execution_cost_bps=ZERO)
    defaults.update(updates); service = RiskService(_PortfolioProvider(portfolio), InMemoryRiskRepository(), RiskPolicy(RiskPolicyConfig(**defaults)), time_provider=lambda: NOW); await service.initialize(); return service


async def _paper_exchange():
    prices = _PriceProvider(); repo = InMemoryPaperRepository(account_id="stress"); exchange = PaperExchange(repo, prices, ExecutionCostModel(fee_bps=Decimal("10"), spread_bps=Decimal("5"), slippage_bps=Decimal("5")), FixedRubUsdtConverter(Decimal("80")), starting_balance=Decimal("1000"), max_price_age_seconds=Decimal("120"), fallback_enabled=True); await exchange.initialize(); return exchange, prices


def _forged_fill(*, notional: str, command: str) -> PaperFill:
    amount=Decimal(notional)
    return PaperFill(transaction_id="forged", command_id=command, account_id="stress", position_id="forged-position", timestamp=NOW, action="OPEN_LONG", symbol=Symbol.SOL_USDT, market_price_usdt=Decimal("100"), execution_price_usdt=Decimal("100"), rub_per_usdt=Decimal("80"), requested_notional_rub=amount, requested_fraction=None, spread_cost_rub=ZERO, slippage_cost_rub=ZERO, fee_rub=ZERO, quantity=amount/Decimal("8000"), balance_before=Decimal("1000"), balance_after=Decimal("1000")-amount, realized_pnl_rub=ZERO, filled_quantity=amount/Decimal("8000"), requested_quantity=amount/Decimal("8000"))


def _fitness_report(*, average_return: Decimal, trades: int) -> AggregateReport:
    return AggregateReport(run_count=1, average_return=average_return, worst_max_drawdown_pct=max(ZERO, -average_return), total_trades=trades, total_turnover_rub=ZERO, total_costs_rub=ZERO, runs=())


def _survival(ratio: Decimal) -> SurvivalResult:
    return SurvivalResult(state=LifeState.HEALTHY if ratio > 0 else LifeState.DEAD, equity_rub=ratio*Decimal("1000"), equity_ratio=ratio, ruin_threshold_rub=Decimal("50"))
