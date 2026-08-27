# AgentSandbox

Sandbox (изолированная среда, где агент не может управлять торговлей) реализован
в `src/monster/agents`. Core зависит только от frozen schemas, prepared evidence,
provider protocol и agent repository protocol. SQL adapter находится снаружи в
`monster.storage.agents`.

Capabilities ограничены `READ_BOUNDED_EVIDENCE`, `WRITE_AGENT_OPINION` и
`WRITE_RESEARCH_RUN`. Отсутствуют TRADE, DATABASE_QUERY, WEB_FETCH,
FILESYSTEM_WRITE, SHELL_EXEC, RISK/PAPER/DECISION_MUTATION. В output schema нет
action, quantity, position size или exchange order.

Default concurrency — один, hard maximum — два. Ограничены calls/run, tokens,
output bytes/tokens, retries, request timeout и wall clock. Нет бесконечного
debate. Отказ специалиста даёт explicit incomplete panel/DEGRADED; полный отказ
provider даёт FAILED. Повтор той же identity читает immutable result и не делает
новых provider calls.

Runtime не запускает sandbox автоматически и не подписывает его на ticks,
Decision или Paper fills. Поэтому idle calls равны нулю, а отсутствие LLM не
делает `/ready` финансово false. Анализ запускается только CLI.

Read-only API: `/agents/status`, `/agents/runs`, `/agents/runs/{id}`,
`/agents/runs/{id}/opinions`, `/agents/runs/{id}/conclusion`, `/agents/usage`.

Before any provider request, `TemporalFirewall` validates the sealed bundle
under `temporal-integrity-v1`. Future, backfilled-as-live, post-decision outcome
or tampered evidence rejects the whole run with zero calls and append-only
audit. Full rules are in `TEMPORAL_INTEGRITY.md`.

The runtime default is `DisabledProvider`: explicit `PROVIDER_DISABLED`, zero
external calls and zero cost. `DeterministicAgentModelProvider` is available
only for tests and explicit local diagnostics. No network model provider is
implemented or configured in Phase 9.0A.1.
