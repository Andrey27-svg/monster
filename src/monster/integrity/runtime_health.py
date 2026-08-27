from monster.integrity.models import RuntimeHealthSummary, RuntimeOperationalState


def summarize_runtime_health(
    *, process_up: bool, market_connected: bool, market_fresh: bool,
    analytics_fresh: bool, decision_active: bool, financial_ready: bool,
) -> RuntimeHealthSummary:
    reasons: list[str] = []
    if not process_up:
        state = RuntimeOperationalState.PROCESS_DOWN
        reasons.append("PROCESS_NOT_RUNNING")
    elif not market_connected or not market_fresh:
        state = RuntimeOperationalState.PROCESS_ALIVE_MARKET_BLIND
        reasons.append("MARKET_DISCONNECTED" if not market_connected else "MARKET_STALE")
    elif not analytics_fresh or not decision_active:
        state = RuntimeOperationalState.PROCESS_ALIVE_ANALYTICS_STALE
        reasons.append("ANALYTICS_STALE" if not analytics_fresh else "DECISION_INACTIVE")
    elif not financial_ready:
        state = RuntimeOperationalState.PROCESS_ALIVE_FINANCIAL_BLOCKED
        reasons.append("FINANCIAL_NOT_READY")
    else:
        state = RuntimeOperationalState.OPERATIONAL
    return RuntimeHealthSummary(
        state=state, process_up=process_up, market_connected=market_connected,
        market_fresh=market_fresh, analytics_fresh=analytics_fresh,
        decision_active=decision_active, financial_ready=financial_ready,
        reasons=tuple(reasons),
    )
