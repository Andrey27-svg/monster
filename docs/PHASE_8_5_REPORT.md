# Phase 8.5 — Trade Autopsy & Causal Memory

## Result

Implemented a deterministic downstream investigation layer for completed Paper
trades: frozen causal protocol, three knowledge modes, duration-aware timeline,
market benchmark/event study, lead/lag, MAE/MFE, cost/path diagnostics,
competing hypotheses, separate process/outcome quality, immutable revisions,
multi-label experience memory, aggregate reads, API and bounded resumable CLI.

The layer has no dependency edge into Features, Scanner, baseline-v1, Decision,
Risk or Paper. It uses no LLM, agents, GPU, private API, server or real orders.
No new 30-day trading replay was run.

## Real saved-trade pilot

The pilot read the accepted saved 30-day account
`5b5fa7d8-f445-5ddb-9ccb-35db29792134`; it did not replay trading. A stratified
20-trade sample contains 10 wins, 10 losses, 11 traded symbols and holding periods
from 60 to 3,600 seconds.

Primary attributions: 8 `FALSE_BREAKOUT`, 2 `SYSTEMIC_MARKET_MOVE`, 1
`LATE_ENTRY`, 1 `NORMAL_STATISTICAL_WIN`, and 8
`MULTIFACTOR_UNRESOLVED` (UNKNOWN rate 40%). Process quality: 17 `BAD`, 3
`UNCERTAIN`. Multi-label counts include systemic 18, late-entry 17 and false
breakout 10.

These are frozen-rule diagnostics on a deliberately representative, non-random
small sample—not causal proof or evidence that changing the strategy would help.
The high late-entry/systemic overlap is an explicit validation concern: v1 may be
sensitive and requires future pre-registered forward evaluation, not tuning on
these trades.

External Phase-8 sources began after the historical trade month and are
incomplete. All pilot autopsies therefore used `MARKET_ONLY`; reports say
`EXTERNAL_EVIDENCE_DISABLED`/incomplete coverage rather than claiming no news
existed. No completed trade with Phase-8 `LIVE_OBSERVED` evidence was available.

## Resources and persistence

The final evidence-fingerprinted 20-trade revision took 3.894 s total
(0.195 s/trade): evidence loading averaged 0.094 s/trade, analysis plus append
write averaged 0.092 s/trade, and the aggregate query took 0.027 s. Peak RSS was
102,948,864 bytes (about 98.2 MiB).

The final three relations occupy 1,327,104 bytes, or 1,040,384 bytes above the
empty indexed schema. This deliberately includes 20 pre-hardening records and 20
linked final revisions; aggregate sample size remains 20 logical trades. The final
revision added 327,680 bytes. Exact resume took 2.676 s (0.134 s/trade), inserted
no autopsy/experience and produced zero storage growth. PostgreSQL contains 40
immutable autopsy payloads, 40 experience payloads and 522 compact lifecycle,
hypothesis and revision audit events. Always-rolled-back probes confirmed that
UPDATE and DELETE are rejected on all three relations.

## Validation boundary

Synthetic scenarios A–L cover systemic crash, asset event, news after move, copy
cascade, lucky win, ordinary loss, late entry, cost damage, venue anomaly,
UNKNOWN, backfilled evidence and correction revision. Tests also cover mode
separation, timeline, benchmark-relative metrics, no-look-ahead process quality,
gaps, missing books, source reliability vs impact, deterministic identity,
SQLite round-trip, API and financial isolation.

The complete suite passes 449 tests, including 30 new Phase 8.5 tests; `compileall`
is clean. PostgreSQL migration is `20260811_0018 (head)`, `alembic check` reports
no pending operations, and all evidence tables reject UPDATE/DELETE.

## Limitations

- 1m OHLCV cannot reveal intraminute path, queue position or historical depth.
- Phase-8 external coverage is small and absent for the accepted historical month.
- Stored cross-exchange/regime observations are sparse outside their retained windows.
- Attribution rules are engineering priors, not calibrated probabilities.
- Representative pilot selection is not an unbiased statistical sample.
- No counterfactual proves what would have happened under another entry/exit.
- Process classification can remain uncertain when compact historical linkage is incomplete.
