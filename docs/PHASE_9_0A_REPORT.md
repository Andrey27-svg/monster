# Phase 9.0A — bounded multi-agent sandbox report

## Verdict

Implementation provides a research-only sandbox over prepared evidence. It adds
no executable trade action, strategy learning, automatic live calls or edge into
Scanner, Decision, Risk or Paper. `baseline-v1` and the sealed Phase 8.6 forward
cohort remain outside the write set.

## Architecture and evidence

Six roles are supported: Bull, Bear, News, Source, Skeptic and Coordinator. The
first four inspect the same immutable bundle independently. Skeptic receives the
bundle plus their structured outputs; Coordinator receives that panel plus the
critique. The graph is fixed at six calls, defaults to one worker and has a hard
maximum of two.

Every evidence item has a content-derived ID. The bundle is deterministically
selected and bounded by per-kind counts, total count, excerpt count/length, bytes
and estimated tokens. Knowledge modes preserve live-known, retrospective
BACKFILLED and MARKET_ONLY boundaries. No arbitrary DB/web/file/shell object is
part of the provider contract.

## Grounding and security

Grounding (привязка вывода к конкретным доказательствам) is enforced after model
output. Invalid references make an opinion invalid and are excluded from the
conclusion. No-reference facts become `UNSUPPORTED`. Prompt injection
(вредоносная инструкция внутри внешнего текста) remains separately wrapped data.
The validator rejects financial commands, URLs, code/shell/SQL/secret requests,
schema mismatch, non-finite values and oversized output.

Only concise claims, evidence/counterevidence, uncertainty and conclusions are
stored. Hidden chain-of-thought is neither requested nor persisted. Strength is
categorical. `ABSTAIN` (отказ делать вывод при недостатке данных) is valid.

## Provider, budgets and persistence

Tests and pilot use the deterministic provider. An optional vendor-neutral JSON
HTTP adapter is explicit CLI-only and needs empty-by-default environment fields;
credentials never enter evidence or storage. Usage records requests, input/output
tokens (небольшие единицы текста), latency and nullable cost. Cost is never
invented when provider metadata is absent.

Migration 0020 creates four compact append-only tables for runs, opinions,
conclusions and audit. Exact reruns are idempotent. Prompt, provider, bundle and
protocol fingerprints form run identity. Read-only API and an explicit local CLI
are available. Runtime idle calls are always zero.

## Phase boundary

Phase 9.0B Agent Evaluation and Phase 9.0C Shadow Decision are not implemented.
There is no claim that agents improve return, and no prompt tuning against PnL.
No private exchange API, real order, local GPU model or permanent server is added.

## Verification and bounded pilot

- Full regression: 525 passed; 47 tests are under `tests/agents`.
- `compileall` and `git diff --check`: clean.
- Alembic: `20260812_0020 (head)`; `alembic check` reports no operations.
- PostgreSQL mutation probes rejected UPDATE and DELETE on all four agent tables.
- Active Phase 8.6 experiment before/after remained revision
  `93b38e2b-b7a5-5e89-af94-d9577f9c26ec`, state `COLLECTING`, N=0, fingerprint
  `bc57bb...89021`, baseline fingerprint `656b663e...1445`.

The real saved-history pilot read 10 existing immutable autopsies and created 10
research runs with deterministic provider: 10 COMPLETED, 60 bounded calls, 40
abstentions, zero unsupported claims, zero invalid IDs/Skeptic flags and 10
`INSUFFICIENT_EVIDENCE` coordinator states. Bull/Bear disagreement was zero
because these MARKET_ONLY autopsy bundles contained risk/counterevidence but no
independent constructive evidence. Runtime was 1.64 s. This is pipeline
validation, not evaluation of financial quality.

The deterministic provider reported 201,714 approximate input tokens and 15,840
output tokens; actual API cost is zero and no real LLM pilot ran
(`REAL_LLM_PILOT_NOT_RUN`). A compact artifact-only benchmark estimated average
bundle 1,904 bytes, peak RSS 45,596,672 bytes and average uncompressed structured
run 11,477 bytes. Linear payload-only projections are about 1.15 MB / 11.48 MB /
114.77 MB for 100 / 1,000 / 10,000 runs; PostgreSQL page/index overhead is larger.
The actual 10-run indexed PostgreSQL footprint was 1,105,920 bytes.

Synthetic scenarios A–P and explicit security cases pass. No new 30-day trading
replay, financial evaluation, strategy optimization or automatic live call ran.
