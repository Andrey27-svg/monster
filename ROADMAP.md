# Monster roadmap

This repository-local roadmap records implementation status. Product scope and
phase boundaries remain governed by `PRODUCT.md` and the accepted phase specs.

| Phase | Status | Result |
|---|---|---|
| 0–1 | Complete | Core service, normalized Binance market data, PostgreSQL/Alembic |
| 2 | Complete | Deterministic OHLCV features |
| 3 | Complete | Scanner / attention layer |
| 4–4C | Complete | Paper execution and market realism iterations |
| 5 | Complete | Risk foundation |
| 6–6.7A | Complete | Decision, Experiment Lab, bounded replay, immutable audit/archive |
| 6.75 | Complete | Binance + Bybit public Spot shadow intelligence |
| 7.0 | Complete | Deterministic market regime and systemic shock guard, shadow-only |
| 7.5 | Complete | Deterministic Stress/Adversarial Lab, immutable audit and threat protocol |
| 7.6 | Complete | Durable local runtime, hard-kill reconciliation, gap provenance and verified backup |
| 8.0 | Complete | Public source registry, bounded collection, provenance, claims/events and no-look-ahead timeline |
| 8.5 | Complete | Deterministic post-trade autopsy, competing hypotheses and immutable experience memory |
| 8.6 | Implementation complete; collecting | Preregistered live Paper forward evidence, immutable enrollment/result and interim reporting |
| 9.0A | Complete | Bounded evidence-only research agents, adversarial critique and non-trading coordinator |
| 9.0A.3 | Complete | Read-only Decision funnel, baseline rejection diagnostics and Phase 8.6 watchdog |
| 9.0A.4 | Complete | Event-driven live Decision runtime wiring with recovery, provenance and idempotency gates |
| 9.0A.5 | Complete | Read-only forward calendar/LIVE/decision/provenance coverage with UTC distribution and temporal honesty |
| 9.4 | Partial: architecture complete, evidence gate closed | Six preregistered context-aware hypotheses; zero joint historical overlap, no financial run, no shadow candidates |
| 9.4.2 | Code complete; activation on next normal restart | Coverage diagnostics, bounded historical warmup, RS/stablecoin wiring and CLI window hotfix; no financial changes |

## Phase 7.0 exit state

- Multi-dimensional regime and systemic shock states are versioned, explainable,
  reproducible and fail closed on critical data failure.
- Live, 6h, 1d, deterministic checkpoint/resume and retrospective 30d market-only
  validation are complete.
- Existing 30d `baseline-v1` result is unchanged; no new trading replay was run.
- Read-only API, immutable PostgreSQL audit, bounded memory and resource telemetry
  are available.
- Phase 7.0 does not enforce recommendations and does not alter Scanner, Decision,
  Risk, Paper, fill assumptions or execution.

## Phase 7.5 exit state

- 45 deterministic attacks: 42 PASS, 0 FAIL, 2 DEGRADED, 1 NOT_APPLICABLE.
- Two real CRITICAL authorization defects were fixed and retain original failure
  fingerprints plus regression reruns; unresolved CRITICAL/HIGH findings are zero.
- Compact PostgreSQL audit is append-only and rejects UPDATE/DELETE.
- One-worker synthetic and short historical validation are bounded; no new 30-day
  trading replay, strategy tuning or financial threshold change occurred.
- Medium follow-up: hard-kill reservation reconciliation, a separately versioned
  cross-venue enforcement policy, and deterministic thesis-family identity.

## Historical gate before Phase 8.0

Phase 8.0 requires a separate approved specification. Do not weaken the immutable
laws or use the Phase 7.5 scenarios as a tuning target. Unattended execution would
first require durable hard-kill reconciliation. LLM/agents/evolution remain out of
scope.

## Phase 7.6 exit state

- Durable lifecycle distinguishes clean shutdown from an unfinished session
  without treating heartbeat as financial truth.
- Paper ledger/fills/positions and Risk reservations reconcile from authoritative
  evidence; proven states recover idempotently and ambiguity fails closed.
- Binance/Bybit public 1m recovery is bounded, resumable and provenance-aware;
  unrecoverable raw trades/order books remain explicit.
- Runtime catch-up cannot create phantom trades or offline stop fills.
- Runtime API/CLI and compressed verified PostgreSQL backup with isolated restore
  smoke and bounded retention are available.
- `baseline-v1` and financial parameters are unchanged; no new 30-day trading
  replay, private API, real trading, LLM, agents or Phase 8 work was added.

## Phase 8.0 exit state

- Three bounded public RSS/Atom sources operate through a versioned registry and
  isolated collectors; incomplete history remains explicitly `PARTIAL`.
- Immutable documents, observations, clusters, provenance, claims, event revisions,
  status corrections, reliability profiles and compact audit are in PostgreSQL.
- `MONSTER_KNOWN_AT_TIME` and `HISTORICAL_RESEARCH` are distinct and covered by
  no-look-ahead tests; timeline/API produce evidence without causal conclusions.
- External source health is separate and never weakens existing market readiness.
- Scanner, baseline-v1, Decision, Risk and Paper are unchanged. No new 30-day
  replay, LLM, agents, private API or real trading was introduced.

## Phase 8.5 exit state

- `causal-protocol-v1` was frozen before real examples; categorical evidence never
  becomes a fake causal probability.
- Completed saved trades produce immutable, revisioned timelines, market-relative
  metrics, multiple hypotheses, separate process/outcome quality and experience.
- LIVE, retrospective and market-only knowledge remain explicit; incomplete news,
  market gaps and missing historical order books degrade honestly.
- A bounded 20-trade saved-history pilot and exact resume completed without a new
  trading replay or financial mutation.
- No strategy learning, LLM, agent, private API, real order or Phase 9 code exists.

## Phase 8.6 exit state

- `forward-evaluation-v1` and H1/H2/H3 were frozen before the real experiment was sealed.
- The real experiment is `COLLECTING`; no natural trade occurred in the bounded smoke,
  so no financial conclusion is reported.
- New live Paper fills are enrolled exactly once with entry-known evidence; closed
  positions trigger retryable `LIVE_KNOWLEDGE` autopsy and experience linkage.
- Migration 0019, read-only API, bounded CLI/export, milestones and resource/storage
  estimates are complete and verified.
- No strategy tuning, replay rerun, real order, LLM, agent, GPU, server or Phase 9 code exists.

## Phase 9.0A exit state

- Agents consume only deterministic bounded bundles with stable evidence IDs.
- Bull/Bear/News/Source start independently, followed once by Skeptic and Coordinator.
- Outputs are strict, compact and append-only; invalid references and executable commands are rejected.
- No automatic calls, financial influence, strategy learning, Phase 9.0B evaluation or Phase 9.0C shadow decision exists.

## Gate before Phase 9.0B

Phase 9.0B is not started. Require a separate preregistered evaluation protocol,
frozen prompts/provider configurations and sufficient untouched evidence. Agent
consensus must not directly mutate strategy behavior.

## Phase 9.1 exit state

- Point-in-time SPOT universe, stable identity, lifecycle and symbol history exist.
- Survivorship audit and no-future-leakage rules are deterministic and fingerprinted.
- Binance/Bybit public current metadata is bounded and explicitly `PARTIAL`.
- Migration 0021 is downstream non-financial additive and not wired to live symbols.

## Phase 9.2 exit state

- Public unsigned Binance/Bybit funding, OI, spot/perpetual price and public
  liquidation-message normalization exist for the current 12 symbols.
- Deterministic point-in-time snapshots, explicit OI units, no-future evidence,
  cross-exchange conflict and honest per-type coverage are fingerprinted.
- Storage is immutable file-backed research data; no migration or financial
  schema change was required.
- Collection is an explicit bounded pilot, not an application background task;
  failure never changes financial readiness.
- No derivatives value is wired to Scanner, Decision, Risk, Paper, execution,
  baseline-v1 or the active Phase 8.6 experiment.

Phase 9.2 derivatives evidence remains observational and was not used to tune a
strategy; any future strategy research still requires separate preregistration.

## Phase 9.3 exit state

- UTC-aligned 1m/5m/15m/1h/4h/1d reconstruction is deterministic and fail-closed.
- Multi-timeframe alignment, breadth, relative strength, BTC/ETH leadership and
  USDT/USDC health are immutable research-only context.
- Coverage retains complete/partial/missing counts and exact valid/configured
  denominators; unavailable 1d history is not disguised.
- The bounded 48h pilot uses existing 1m storage and three public unsigned stablecoin
  requests; no migration, background task, GPU, replay, or financial wiring exists.

## Phase 9.4 exit state

- Six genuinely context-aware research hypotheses and one optional stablecoin
  stress filter are deterministic, preregistered, fingerprinted and isolated.
- Joint point-in-time Phase 9.2/9.3 evaluable coverage is 0/2,879 minutes: OI is
  approximately one hour, basis/context/stablecoin are single snapshots, and the
  saved derivatives/context snapshots are not contemporaneous.
- No financial primary run was executed; the one bounded functional sanity pass
  produced `NO_SHADOW_CANDIDATES` and proves no edge.
- Production, `baseline-v1`, Phase 8.6, Decision, Scanner, Risk, Paper and
  execution remain unchanged. No migration or database write exists.

Parallel Shadow Arena is not started. It requires a separately approved data
accumulation/validation protocol and sufficient untouched joint coverage.

## Phase 9.1.1 — Alternative Strategy Research Pack v1

- Six research-only deterministic entry families use one frozen config each.
- Shared point-in-time replay, execution economics, Risk adapter and exit policy
  isolate entry quality from money-management differences.
- Cash, equal-weight Buy & Hold and unchanged accepted baseline-v1 are controls.
- Symbol, chronological-block and trade-overlap metrics are immutable artifacts.
- This is exploratory development-sample research, not proof of edge; no winner
  is connected to live, Paper or Phase 8.6.

Any next validation step requires a separate preregistration and unseen period.
The Phase 9.1.1 strategy artifacts contain no Phase 9.2 derivatives evidence.
