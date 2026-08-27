# Phase 8.6 implementation report

Phase 8.6 implements preregistered forward evidence accumulation around new live
Paper trades. The implementation is complete; financial evidence accumulation is
still `COLLECTING` and no profitability conclusion is possible.

Final verification collected and passed 478 tests, including 29 Phase 8.6 tests;
`compileall`, `git diff --check`, Alembic head and the real PostgreSQL immutable
trigger probe also passed.

## Frozen real experiment

- name: `phase8.6-forward-baseline-v1-20260811`;
- id: `865af814-d8c4-5024-8758-fc0c76d6b689`;
- sealed: `2026-08-11T14:38:06.161200Z`;
- state: `COLLECTING`;
- baseline: `baseline-v1`;
- baseline fingerprint: `656b663e53a9dfa4041606648434aab1133168b0d83604cda0040cd229091445`;
- financial cohort fingerprint: `a414e48889bcedb869566a997ce6e7843756852959fdcc706345757c55b4d59d`;
- diagnostic fingerprint: `129b706be631a4236eab86593edba719e1c28ee895cc123ef1815f06ad00ccec`;
- source registry fingerprint: `6d6863d27e571c5f9ab07e73e18d6e5f72760888594aaee43c07e9098b5f90b1`.

The universe is the existing 12 USDT symbols. Binance Spot is the primary market;
Bybit Spot remains shadow-only. No financial threshold or Phase 6 30-day result
was changed and no new replay was run.

## Live verification

The final permitted public-network pass reached analytical `ready=true` for all
12 symbols with runtime `LIVE`, PostgreSQL `CONSISTENT`, 336 Binance trade events,
336 unique trade IDs and zero duplicate IDs. All three configured public
intelligence sources were healthy. Peak working set was 148,914,176 bytes; the
59.55-second live pass averaged 20.13% of one CPU core.

No natural new `baseline-v1` Paper entry occurred in the bounded window. Therefore
candidate/enrolled/completed/autopsied counts are all zero. Gross/net PnL, fees,
turnover and exposure are zero; per-trade expectancy, profit factor, win rate and
drawdown are undefined, not zero. Cash benchmark is zero. BTC/equal-weight
benchmarks are unavailable because no complete 1m seal-boundary candle exists;
the implementation refuses to invent a boundary price.

The integration suite uses synthetic Paper records only in temporary in-memory or
SQLite test environments. It proves automatic exactly-once enrollment, partial
close handling, crash recovery, immutable losses, retryable autopsy, no-look-ahead,
milestones and reporting. Synthetic rows never enter the real experiment.

## Storage and resources

Migration `20260811_0019` adds six append-only tables. Six PostgreSQL triggers
reject UPDATE/DELETE; an actual rejected mutation probe passed. Current fixed
relation footprint is 548,864 bytes. A 100-trade temporary SQLite integration
benchmark measured 1,056,768 bytes growth, or 10,567.68 bytes per completed and
autopsied trade. Linear planning estimates (excluding database page-level steps,
autopsy/source tables already owned by earlier phases and backups) are about
0.10 MiB at N=10, 0.30 MiB at N=30, 0.50 MiB at N=50, 1.01 MiB at N=100,
5.04 MiB at N=500 and 10.08 MiB at N=1000.

## Safety conclusion

The collector is one-way and observational: Decision -> Risk -> Paper -> Forward
evidence -> live autopsy/experience/report. It has no order-placement interface.
Replay, synthetic/manual test and pre-seal candidates are retained as explicit
exclusions. A changed financial fingerprint pauses collection. Diagnostic
revisions remain append-only and do not reclassify the financial cohort.

Phase 9 is not implemented. Its development should not begin from this empty
financial sample. Reconsider only after operational stability plus at least N=30
for early descriptive analysis; N=100 is the first preregistered meaningful
cohort, still without an automatic profitability claim.
