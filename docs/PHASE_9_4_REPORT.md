# Phase 9.4 — Strategy Research v2 + Shadow Candidate Selection

## VERDICT: PARTIAL

The research architecture, six preregistered v2 hypotheses, temporal guards,
common contracts, candidate gate, immutable artifacts, tests, and one bounded
functional sanity pass are complete. A financial primary run was correctly not
performed because joint point-in-time historical coverage is zero.

**NO EDGE PROVEN. NO_SHADOW_CANDIDATES.**

## 1–3. Historical overlap and source coverage

Corrected append-only audit:

| Data | Available period (UTC) | Count / coverage | Provenance |
|---|---|---|---|
| Spot development control | 2026-07-09 00:00 — 2026-08-08 00:00 | 524,400 candles, 12 symbols | BACKFILLED |
| Complete multi-timeframe candles | 2026-08-16 12:10 — 2026-08-18 12:04:59.999 | 9,704, partial overall | BACKFILLED/LIVE_OBSERVED/RECONSTRUCTED |
| Context + breadth + relative strength | 2026-08-18 12:09:51.105404 only | 1 final snapshot, 12 symbols | mixed |
| Stablecoin health | 2026-08-18 12:09:48.258573 — 12:09:51.105404 | 3 points, 2 stablecoins | LIVE_OBSERVED/RECONSTRUCTED |
| Funding | 2026-08-08 16:00 — 2026-08-18 08:49:18.179 | 744, 12 symbols | BACKFILLED/LIVE_OBSERVED |
| Open interest | 2026-08-18 07:45 — 08:49:31.772 | 336, 12 symbols | BACKFILLED/LIVE_OBSERVED |
| Basis inputs | 2026-08-18 08:49:17.001 — 08:49:18.471 | 36, 12 symbols | LIVE_OBSERVED |

Configured sanity period: 2026-08-16 12:10:00 — 2026-08-18
12:09:51.105404 UTC, 2,879 one-minute timestamps. Eligible timestamps requiring
contemporaneous OI, funding, basis, breadth, multi-timeframe, relative strength,
and stablecoin evidence: **0**. Ineligible due missing/stale joint evidence:
**2,879**. Coverage: **0%**.

The old Phase 9.1.1 spot sample does not overlap the Phase 9.2/9.3 pilots. The
only derivatives and market-context snapshots are more than three hours apart,
above the preregistered 600-second freshness limit. There is no historical
market-context/stablecoin snapshot series, OI covers only about one hour, basis
is a single snapshot, and Phase 9.3 has no complete 1d context.

The original sealed audit correctly concluded zero overlap but initially showed
null/zero Phase 9.1.1 metadata because that artifact wraps fields under
`manifest`/`comparison`. It was not overwritten. An append-only correction
records the exact spot period/count and explicitly states that the financial
conclusion did not change.

## 4–5. Families and preregistered configurations

| Strategy | Main frozen thresholds | Config fingerprint |
|---|---|---|
| Leverage buildup continuation | return1h >= 0.2%; OI15 0.5–2.5%; breadth >= 60%; basis <= 0.3%; non-extreme funding; supportive 1h/4h | `492e2e9f9bc94ead6c6bce74fccda9db3bbd86d61a137c482b2683c97ab87a94` |
| Frozen baseline-copy + crowding filter | block strongly-positive funding, OI15 >= 2%, extreme basis, breadth < 40%, bearish alignment | `70fa2ab37b7f40fcf9722103ca91010fcd1ed8b292e6ce480a4e4aab8a703ebd` |
| Deleveraging recovery | prior deleveraging/stress; normalized funding/OI; stabilized price; recovering breadth >= 50% | `ff43ec087d3330b629e61eddd9476fec6ff9467a569b9316a6a5ad708e4c791d` |
| Broad participation | asset1h >= 0.1%; EW market >= 0.05%; breadth >= 67%; supportive leadership/RS/1h/4h | `2e6ec968f0d91d4ca4787e086a59abc8d600907ed11a8220dd53e9f15edcdbb4` |
| RS + derivatives confirmation | beat BTC/ETH/EW by >= 0.3%; strong RS; stable/rising OI; acceptable funding/basis; 1h up | `b1ffd1482e832893adb2452be1c7878fea8684c5d116d607a815dec0cc022661` |
| MTF pullback in risk-on | complete positive 4h/1d; 1h up; 5m/15m pullback -1%…-0.05%; breadth >= 67%; strong RS; volatility guard | `3286e9b6af3be582de7d6f5c1cec04028d21b10a9edf12ea4bd9318282f02d6c` |

The stablecoin-stress context filter is implemented independently and blocks
`DEPEG_RISK`/`SEVERE_DEPEG`; it is not an entry or production Risk rule.

## 6–8. Immutable identity

- preregistration manifest fingerprint:
  `80bacb1ced06eda3ae1a815517ee66d2cd7067e68ee962a5909628781e961869`;
- dataset fingerprint in the sealed run:
  `bf223b33921ae7d1440ad57ca5ca13a2e1c7e95e70aa7be0ea8c2e72c45e7713`;
- sanity result fingerprint:
  `f9aea5a2878ea9554205d0d4e85338c257492d85f8de3175e656c0c465abd967`;
- candidate gate fingerprint:
  `37b35291fe490d2aa8b8bff813277c11c8bcd773a6e4d7e1fd7da83a9fe83577`;
- metadata correction fingerprint:
  `860768a0a57b33345fbd0e98c3ba2a10f51d2a3fcf1fe9345056b8bb55527fc0`;
- corrected audit fingerprint:
  `731f816b1eaab9a7ffd261cce26f4a2fe6f7957375825b6f8404191650178fc4`.

The gate was fixed before evaluation: >=30 trades, >=80% coverage, positive net
expectancy after costs, PF>1, return>Cash, DD<=10%, costs/gross-profit<=50%, at
least 3 profitable symbols, concentration<=50%, and activity in at least 2
chronological blocks.

## 9. Comparison table

| Strategy | Coverage | Valid opportunities | Trades | Return / PnL / PF / expectancy / DD | Verdict |
|---|---:|---:|---:|---|---|
| Leverage buildup continuation | 0% | 0 | 0 | N/A — no financial run | REJECT: insufficient evidence |
| Baseline-copy + crowding filter | 0% | 0 | 0 | N/A — no financial run | REJECT: insufficient evidence |
| Deleveraging recovery | 0% | 0 | 0 | N/A — no financial run | REJECT: insufficient evidence |
| Broad participation | 0% | 0 | 0 | N/A — no financial run | REJECT: insufficient evidence |
| RS + derivatives confirmation | 0% | 0 | 0 | N/A — no financial run | REJECT: insufficient evidence |
| MTF pullback in risk-on | 0% | 0 | 0 | N/A — no financial run | REJECT: insufficient evidence |
| Cash | same period | N/A | 0 | 0%, but not a financial comparison run | control only |

Frozen baseline-v1 and Phase 9.1.1 percentages are not compared directly because
their 2026-07-09…08-08 dataset is not the Phase 9.4 period. Buy & Hold was not
computed for a zero-coverage strategy dataset. This avoids a false apples-to-
oranges comparison.

## 10–13. Coverage, symbol/time robustness, contribution

Each strategy reports 0 / 2,879 eligible context minutes, 2,879 ineligible
minutes, zero valid opportunities, and 12 final-snapshot fail-closed blocks (one
per symbol). This is not full-exchange coverage.

BTC, ETH, SOL, BNB, XRP, DOGE, ADA, AVAX, LINK, DOT, LTC, and BCH each have:
0 trades, PnL/expectancy/DD N/A, strategy-evaluable context coverage 0%.
The three chronological blocks likewise have zero valid financial observations;
no random split or fabricated robustness claim was made.

Context contribution on the real artifacts: zero evaluable technical entries,
zero allowed entries, 12 fail-closed evaluations per family, and zero
retrospective outcomes used in decision logic. The architecture can separately
report potential/allowed/blocked entries when a valid dataset exists.

## 14–16. Costs, drawdown, and expectancy

Preregistered common assumptions are fee 10 bps, spread 5 bps, slippage 5 bps,
historical close approximation, RUB/USDT 80, common Risk fingerprint
`2a65fbfd...031ca7`, and shared exit fingerprint `0651669e...60b50`.

No financial run was executed. Therefore fees, turnover, drawdown, gross
expectancy, and net expectancy after costs are **N/A**, not evidence of zero
cost/risk or flat strategy performance. Numeric zeros in the machine-readable
sanity schema are structural placeholders accompanied by an explicit warning.

## 17–20. Verdicts and shadow selection

All six families are `REJECT` for the current dataset because the minimum trade,
coverage, expectancy, PF, return-over-cash, symbol robustness, cost, and time-
distribution gates cannot be evaluated or passed. No “least bad” family was
selected.

Outcome: **NO_SHADOW_CANDIDATES**. No `shadow_candidates.json` was created,
because the specification reserves it for 1–5 passing strategies. The immutable
empty selection is stored as `candidate_selection.json`.

**NO EDGE PROVEN.** `REJECT` here primarily means insufficient comparable
evidence, not evidence that the economic hypotheses are permanently false.

## 21–24. Verification and resources

- Phase 9.4 tests added: 49;
- complete repository suite after implementation: 838 passed, 0 failed;
- compileall: passed;
- bounded run start/end: 2026-08-18 13:14:37.671824 — 13:14:37.719538 UTC;
- runtime: 0.0473 seconds;
- rows/bundles processed: 12;
- peak RSS: 62.94 MiB;
- average process CPU: 8.34%;
- workers: 1;
- GPU: unused.

## 25. Storage and schema impact

Only create-once JSON research artifacts under `artifacts/phase9_4/` were added.
Database writes: 0. No table, schema, migration, collector, background task, or
port was added. Alembic remains `20260817_0021 (head)`.

## 26–29. Production safety

Before state, captured 2026-08-18 12:41:05 UTC:

- port 8000 owner/PID: 17788;
- process start: 2026-08-18 13:57:08.3475526 +03:00;
- Monster LIVE; DB OK; Binance WARN; Bybit WARN;
- `/ready=true`, financial readiness=true, new risk allowed=true;
- Decision ACTIVE / PIPELINE_ACTIVE; 720 evaluations/hour = 12/min;
- Phase 8.6 id `865af814-d8c4-5024-8758-fc0c76d6b689`;
- state COLLECTING, N=0;
- baseline fingerprint `656b663e53a9dfa4041606648434aab1133168b0d83604cda0040cd229091445`;
- financial config fingerprint `a414e48889bcedb869566a997ce6e7843756852959fdcc706345757c55b4d59d`;
- experiment fingerprint `bc57bb214150cd7a5718ebe907150fe12e32eb606501bfbe669b42231ff89021`.

Production was not stopped or restarted. No Uvicorn, Docker/Postgres control,
private API, futures order, leverage, short, LLM, GPU, Population, Evolution, or
live Paper trade was used.

After state, captured 2026-08-18 13:26:15 UTC:

- port 8000 owner/PID: 17788; original process start unchanged;
- Monster LIVE; DB OK; Binance WARN; Bybit WARN;
- `/ready=true`, financial readiness=true, new risk allowed=true;
- Decision ACTIVE / PIPELINE_ACTIVE; 720 evaluations/hour = 12/min;
- Phase 8.6 id unchanged, state COLLECTING, N=0;
- baseline, financial-config, and experiment fingerprints exactly unchanged;
- Alembic `20260817_0021 (head)`.

Thus the production PID, runtime state, financial permissions, active experiment
identity, and all frozen financial fingerprints are identical before/after.

## 30. Recommendation

Do **not** build the Parallel Shadow Arena yet. First accumulate or reconstruct,
under a separately preregistered temporal policy, a sufficiently long
point-in-time series containing contemporaneous OI, funding, basis, 1h/4h/1d
context, breadth, relative strength, and stablecoin health for the 12-symbol
universe. The next data gate should prove >=80% strategy-evaluable coverage and
enough chronology for at least three meaningful blocks before any financial
primary run.

Do not deploy a candidate, tune these thresholds, rerun this phase on the same
evidence, or begin Parallel Shadow Arena automatically.
