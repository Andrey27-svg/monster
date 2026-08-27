# Runtime schema compatibility policy

Monster fails closed when the schema revision recorded by the last runtime that
reached `LIVE` differs from the application revision. A revision change is not
compatible merely because it is newer.

## Decision classes

- `FINANCIAL_STATE_INCOMPATIBLE_SCHEMA_CHANGE`: blocks automatic startup and
  requires recovery investigation.
- `NON_FINANCIAL_ADDITIVE_COMPATIBLE_SCHEMA_CHANGE`: may start automatically
  only when an immutable versioned manifest and all runtime evidence checks pass.

The compatibility anchor is the most recent session that actually reached
`LIVE`. A failed `RECOVERY_REQUIRED` startup cannot become a new trust anchor.
Runtime sessions, transitions, recovery events and forward audit remain
append-only.

## Approved transitions

`20260811_0019 -> 20260812_0020` is approved with this manifest:

- class: `NON_FINANCIAL_ADDITIVE_COMPATIBLE_SCHEMA_CHANGE`;
- affected domain: `AGENT_SANDBOX_ONLY`;
- adds only `agent_research_runs`, `agent_opinions`, `agent_conclusions` and
  `agent_audit_events`;
- modifies and removes no relations;
- preserves Account, Ledger, Fills, Positions, Paper, Risk, Decision, Scanner,
  Features, Execution, baseline-v1 and Forward Validation domains.

`20260812_0020 -> 20260817_0021` is separately approved as
`NON_FINANCIAL_ADDITIVE_COMPATIBLE_SCHEMA_CHANGE`, affects only
`RESEARCH_UNIVERSE_ONLY`, and adds only the four `universe_*` evidence
relations. It modifies/removes no relation and receives the same strict
financial and active-forward fingerprint verification. Compatibility is never
transitive: skipped revision chains are not inferred.

Before allowing startup, Monster recomputes and verifies:

- the critical runtime financial configuration fingerprint against the LIVE
  anchor session;
- current feature, scanner, decision, risk, paper execution, regime, shock,
  baseline and forward-protocol component fingerprints;
- the financial cohort fingerprint (`all`);
- the immutable payload fingerprint of every active sealed, collecting or paused
  forward experiment;
- each active experiment's financial configuration and frozen component
  fingerprints against the current runtime.

Missing, empty or incomplete active-forward evidence is blocking for this
registered transition. A mismatch in any financial or
active-forward fingerprint is blocking even for the registered additive
transition.

## Unknown revisions

All unregistered revision pairs, reverse transitions, skipped chains and
financial migrations remain incompatible and lead to `RECOVERY_REQUIRED`.
Adding a future compatibility entry requires an explicit reviewed manifest; the
policy never infers compatibility from revision ordering.
