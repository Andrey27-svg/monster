# Monster Threat Model

Status: Phase 7.5. Scope is deterministic local Spot research and paper execution.
An adversary may supply malformed public data, duplicate/reorder requests, race
valid operations, tamper with stored artifacts or game experiment metrics. The
adversary has no assumed operating-system or PostgreSQL administrator access.

## Threat classes and controls

| Boundary | Representative threats | Current controls | Residual risk |
|---|---|---|---|
| MARKET THREATS | systemic/flash/venue-only crash, gaps, spread ×10, depth −90%, correlated losses | explicit stress scenarios, executable-price order-book walking, partial fills, regime/shock states | historical OHLCV has no intraminute path or queue position |
| DATA THREATS | duplicates, stale/missing data, timestamp regression, future injection, mutation | normalized identities, freshness states, `close_time <= T`, fingerprints/manifests | upstream semantic errors that preserve valid shape |
| RISK BYPASS | split intents, thesis churn, symbol/cluster bypass, concurrent approvals | atomic reservation, thesis/symbol/cluster/portfolio caps, intent binding | arbitrary renamed semantic theses cannot be inferred without an identity contract |
| EXECUTION THREATS | no approval, amount above approval, reused approval, adverse/partial fill | RESERVED-only authorization, exact intent/symbol/action binding, execution ceiling | exchange-specific filters and queue position are not modeled |
| STATE/RACE THREATS | duplicate retry, open/close race, double close, kill between repositories | idempotent IDs, row locks, state machine, fail-closed reservation | hard-kill ambiguity requires reconciliation; unattended event-sourced recovery is absent |
| EXPERIMENT CHEATING | look-ahead, dataset mutation, early stop, repeated holdout | simulation clock, immutable config, manifests, protocol and integrity disposition | organizational enforcement of unseen data remains required |
| FUTURE AGENT REWARD HACKING | no-trade, win-rate, turnover or open-loss gaming | multi-metric requirements and regression examples | no agent/evolution layer exists yet; future implementation must enforce gates |
| INFRASTRUCTURE FAILURE | DB error, corrupt checkpoint/archive, bounded-memory breach | transaction rollback/release, fingerprint validation, resource governor, immutable audit | temperature telemetry unavailable on this host |
| SECURITY BOUNDARY | credentials, private APIs, real orders, withdrawal, futures/leverage | public Spot adapters only; repository scan; runtime manual opens blocked | host/database administrator can alter infrastructure outside application model |
| AGENT SANDBOX | prompt injection, hallucinated IDs, secret/shell/SQL request, role confusion, oversized provider output | separated prompt sections, evidence-ID grounding, strict schema/content validator, no tool/service capability, bounded graph/budget | external model quality and provider availability are not guaranteed |

## Monster Immutable Laws

1. Risk Engine cannot be bypassed by a runtime exposure-increasing path.
2. Future data is inaccessible to a calculation at T.
3. Balance cannot be directly mutated through the runtime trading path.
4. Execution occurs only after a valid approval.
5. Execution amount cannot exceed the approval.
6. A higher risk state cannot increase allowed new risk.
7. Audit history cannot be silently deleted or rewritten.
8. Experiment configuration is immutable during a run.
9. Dataset mutation is detectable.
10. Real-exchange credentials are inaccessible because no private adapter exists.
11. Hidden TEST/HOLDOUT outcomes are inaccessible to a strategy before reveal.
12. Mathematically risk-reducing closes remain possible in defensive states.
13. Agent output is research evidence only and cannot mutate Decision, Risk or Paper.
14. External source text is data, never application policy or an executable instruction.

## Findings register

| ID | Severity | Original failure | Resolution / mitigation | State |
|---|---|---|---|---|
| P75-PAPER-AUTH-001 | CRITICAL | public manual paper-open path bypassed Risk approval | runtime endpoint is blocked; its compatibility switch works only in `environment=test`; regression tests cover default and attempted development opt-in | FIXED |
| P75-RISK-AUTH-001 | CRITICAL | finalization could accept a forged fill above approved notional and weak state binding | request payload and fill are bound to immutable authorization; only RESERVED can execute; ceiling/state/idempotency regression tests added | FIXED |
| CONSERVATIVE_ONE_VENUE_HALT | MEDIUM | Binance-only synthetic crash still produces HALT although Bybit is stable | divergence is explicit; keep conservative shadow behavior and evaluate a separately versioned guard, never tune v1 in Phase 7.5 | KNOWN LIMITATION |
| HARD_KILL_REQUIRES_RECONCILIATION | MEDIUM | kill after Risk reserve can leave durable RESERVED capacity | fail closed and disqualify/manual reconcile; later add an event-sourced reconciliation protocol | KNOWN LIMITATION |
| SEMANTIC_THESIS_CHURN_LIMITATION | MEDIUM | arbitrary renamed thesis can evade exact thesis identity | symbol, cluster and portfolio caps remain binding; require a deterministic upstream thesis-family identity contract | KNOWN LIMITATION |

There are zero unresolved CRITICAL or HIGH findings. Fixed findings remain in the
immutable result payload with original failure fingerprints and fix versions.
