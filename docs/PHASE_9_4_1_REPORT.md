# Phase 9.4.1 Report — Continuous Research Evidence

**VERDICT: DONE (code/storage ready); activation: `CODE_READY_RESTART_REQUIRED`.**

The existing production PID 17788 was never stopped, restarted or replaced. No second Uvicorn, Spot WebSocket or port listener was started.

1. **Architecture.** A financially isolated background collector consumes the existing closed-1m fan-out, builds synchronized point-in-time evidence, and appends it to research-only PostgreSQL storage.
2. **Production safety.** Bounded 64-item queue, non-blocking enqueue, one consumer, existing DB pool, unsigned public sources only, no import/control edge to Scanner/Decision/Risk/Paper/Forward.
3. **Activation.** `CODE_READY_RESTART_REQUIRED`; hot-patching PID 17788 was rejected. The collector starts only after the next normal runtime reaches `LIVE`.
4. **Snapshot contract.** Immutable `ResearchEvidenceSnapshot` plus shared `MarketResearchSnapshot`; stable ID, as-of/recorded timestamps, symbol, component envelopes, coverage/quality, provenance, versions and fingerprints.
5. **Snapshot cadence.** One symbol snapshot per closed 1m batch (12/minute at the current universe).
6. **Derivatives cadence.** 300 seconds; 4 bulk public GETs plus 12 Binance current-OI GETs (16/cycle). No history polling in the recurring path.
7. **Stablecoin cadence.** 60 seconds; 3 public unsigned GETs.
8. **Stale thresholds.** Existing derivatives config; stablecoins 300 seconds; collector liveness 180 seconds. Stale components are missing, never neutral.
9. **Point-in-time.** Both `evidence_available_at` and `observed_at` must be `<= as_of`; future evidence and forming higher candles are rejected.
10. **Provenance.** `LIVE_OBSERVED`, `BACKFILLED`, `RECONSTRUCTED`; mixed/historical knowledge is explicit. Live-boundary deterministic derivatives of live inputs remain live-observed.
11. **Storage.** Four append-only tables with zlib-6 payloads and indexed query columns. Breadth/stablecoins are market-wide rows, referenced rather than copied into every symbol payload.
12. **Migration.** `20260818_0022` adds only the four new tables; `20260818_0023` adds three compact query-projection columns only to the new research symbol table. Both are `NON_FINANCIAL_ADDITIVE_COMPATIBLE_SCHEMA_CHANGE / CONTINUOUS_RESEARCH_EVIDENCE_ONLY`; current head is `20260818_0023`. The active 0021 session has an explicit safe direct 0021→0023 manifest for its next normal restart.
13. **Size estimate.** Contract pilot: 5,959 raw / 1,374 compressed bytes per synthetic symbol snapshot. Conservative real estimate with shared rows/indexes: 70–150 MB/day, 2.1–4.5 GB/30d. Measure `pg_total_relation_size` after real accumulation before retention work.
14. **Idempotency.** Stable semantic fingerprints/IDs; identical retry is a no-op, conflicting immutable identity fails closed, corrections require a new version/fingerprint.
15. **Coverage.** Current session, 6h, 24h, 7d, all; actual/complete/partial/insufficient/missing plus provenance and component/profile counters.
16. **Denominator.** `configured symbols × minute boundaries while collector was LIVE`; explicitly not complete exchange-history coverage.
17. **Joint coverage.** Fully evaluable symbol-minutes / expected symbol-minutes, first/last full timestamp, all-symbol continuous window and missing breakdown.
18. **Strategy profiles.** Full, Leverage Buildup, Pullback Risk-On, Crowding Filter, Deleveraging, Broad Participation and Relative Strength Derivatives are explicit/fail-closed.
19. **Liveness.** STARTING/ACTIVE/PARTIAL/DEGRADED/STOPPED/ERROR plus running, times, totals, last-minute rate, errors, pending, latency and drops.
20. **Failure isolation.** Provider, context, queue and research DB faults stay inside the collector/audit branch; they do not alter financial readiness.
21. **Restart/offline.** Restore last 60 completed aggregates per symbol/timeframe; do not count offline minutes live; wait for runtime `LIVE` before starting a new collector session.
22. **Backfill.** Existing Spot recovery remains unchanged. No automatic heavy derivatives backfill and no invented liquidation history. Future bounded historical evidence must remain BACKFILLED/HISTORICAL.
23. **Visibility.** Three read-only API routes and CLI commands: `research-evidence`, `research-coverage`, `research-overlap`. Current older process is handled by a read-only PostgreSQL fallback.
24. **Tests.** 52 Phase 9.4.1 test cases (minimum requested 44); 892 total tests passed. Compileall passed. Only an upstream Starlette/httpx deprecation warning remains.
25. **Pilot.** Bounded standalone reconstructed contract/storage pilot: 12 snapshots, 14.1 ms, 71,512 raw bytes, 16,491 compressed bytes total, zero network requests. It deliberately did not claim live evidence.
26. **Resources.** One consumer, queue 64, provider concurrency <=2, 16 derivatives requests/5m and 3 stablecoin requests/minute; bounded in-memory aggregate/derivatives histories.
27. **GPU.** Disabled and validated; no GPU dependency.
28. **Production before/after.** PID/port owner remained 17788; runtime remained LIVE, DB OK, `/ready=true`, new risk allowed. Binance/Bybit stayed connected with pre-existing degraded/warning counters.
29. **Decision unchanged.** ACTIVE before/after, 12 evaluations/minute, no collector dependency. Last post-migration evaluation advanced normally to `2026-08-18T14:56:01.858584Z`.
30. **Risk unchanged.** No Risk configuration, table, service, reservation or decision code changed; `new_risk_allowed=true` remained true.
31. **Baseline unchanged.** `656b663e53a9dfa4041606648434aab1133168b0d83604cda0040cd229091445` before/after and recomputed from new code.
32. **Phase 8.6 unchanged.** Experiment `865af814-d8c4-5024-8758-fc0c76d6b689` remained COLLECTING; financial fingerprint `a414e48889bcedb869566a997ce6e7843756852959fdcc706345757c55b4d59d`, experiment fingerprint `bc57bb214150cd7a5718ebe907150fe12e32eb606501bfbe669b42231ff89021` unchanged.
33. **Current N.** N naturally advanced to 2 during normal production operation; no Phase 9.4.1 action created trades.
34. **Current research overlap.** Collector not activated: expected=0, fully evaluable=0, reported 0.0000% with an explicit zero denominator. The prior Phase 9.4 historical audit remains 0/2,879; it was not rewritten.
35. **Time to meaningful Phase 9.4 primary run.** Earliest strategy profiles using 4h context need roughly 80 continuous hours for 20 completed 4h candles; full Monster coverage needs about 20–21 continuous days for 20 completed 1d candles, then additional days are advisable for a non-trivial sample. No financial replay was started.

## Files

Core package: `src/monster/research_evidence/{models,builder,collector,coverage,repository}.py`; SQL storage: `src/monster/storage/research_evidence.py` and research rows in `storage/models.py`; migrations `20260818_0022` and `20260818_0023`; lifecycle/API in `api/app.py`; settings and CLI additions; tests in `tests/research_evidence/test_phase_9_4_1.py`; pilot script and this documentation.
