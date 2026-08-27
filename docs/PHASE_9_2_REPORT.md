# Phase 9.2 final report — Derivatives Intelligence Foundation

## Verdict

`DONE` for the research/shadow foundation and bounded public-data pilot.
Coverage is intentionally `PARTIAL`: funding and OI were obtained for both
venues and all 12 symbols, while complete historical liquidation data was not
available and the Binance spot bulk request timed out once.

## Safety and production isolation

- The production Monster was not stopped, restarted, or reconfigured.
- No Uvicorn or second long-running collector was started and port 8000 was not
  occupied by this phase.
- No private/signed endpoint, key, order, position, futures trade, margin,
  leverage, short, withdrawal, LLM, agent, GPU, or trading replay was used.
- Scanner, Decision, Risk, Paper, execution, `baseline-v1`, and Phase 8.6 have no
  dependency on `monster.derivatives`.
- Derivatives health always has `affects_financial_readiness=false`.
- No PostgreSQL table or financial contract changed; no migration was created.

Production before and after remained the same process: PID `1832`, listening on
`127.0.0.1:8000`, start time `2026-08-18T07:42:39.2573153+03:00`. After the
pilot it was `LIVE`, database `OK`, `/ready=true`, and
`new_risk_allowed=true`. Binance's existing nonblocking warning remained; Bybit
was `OK`. Alembic remained `20260817_0021 (head)`.

The active Phase 8.6 experiment remained:

- ID: `865af814-d8c4-5024-8758-fc0c76d6b689`;
- state: `COLLECTING`; completed N: `0`; open: `0`;
- baseline fingerprint:
  `656b663e53a9dfa4041606648434aab1133168b0d83604cda0040cd229091445`;
- financial config fingerprint:
  `a414e48889bcedb869566a997ce6e7843756852959fdcc706345757c55b4d59d`;
- experiment fingerprint:
  `bc57bb214150cd7a5718ebe907150fe12e32eb606501bfbe669b42231ff89021`.

These identifiers and fingerprints match the captured before-state.

## Implemented architecture

The new `src/monster/derivatives` package contains:

- `models.py`: frozen observations, identity, classifications, snapshots,
  coverage, health, pilot report, thresholds and fingerprints;
- `normalization.py`: strict Binance/Bybit funding, OI, prices, and public
  liquidation-message parsers;
- `provider.py`: one shared bounded public unsigned GET-only client;
- `service.py`: point-in-time store, validation, deterministic metrics,
  exchange-level and aggregate snapshots;
- `repository.py`: create-once manifest/report and append-only JSONL evidence;
- `scripts/run_derivatives_pilot.py`: explicit bounded pilot with resource and
  rerun guards.

Read-only projections were added at `/operator/derivatives`,
`/operator/derivatives/{symbol}`, and `/operator/derivatives-coverage`, plus
`monster.cmd derivatives [symbol]` and `monster.cmd derivatives-coverage`.
The current production process was deliberately not restarted; CLI safely used
the immutable local artifact fallback.

## Endpoints and capability

Binance public REST: `premiumIndex`, funding-rate history, current OI, 5m OI
history, and public spot ticker price. Bybit public REST: linear/spot tickers,
funding history, and 5m OI history. Both exchanges' public live-liquidation
message formats are normalized, but the REST pilot did not open a second
long-running WebSocket and did not invent a historical liquidation series.

All normalized records distinguish asset, spot instrument, perpetual instrument,
venue, base, quote and OI unit. Binance OI is retained as `CONTRACTS`; Bybit
linear OI as `BASE_ASSET`; supplied quote notional is separate.

## Pilot result

Verified public pilot window: `2026-08-18T08:49:17Z` to
`2026-08-18T08:49:37Z`.

- Symbols: 12/12; venues: Binance and Bybit.
- HTTP attempts: 64; concurrency: 2; timeout: 10 seconds.
- Accepted immutable observations: 1,116.
- Provider errors: one, `BINANCE_SPOT:ReadTimeout`.
- Runtime: 19.990 seconds.
- Peak RSS: 60.28 MiB; reported average process CPU: about 0.20%.
- Artifact size: about 1.92 MiB total (manifest, JSONL and report).
- Database writes: 0; GPU: unused.
- Report fingerprint:
  `104fc95db09031d1732e1982d907987ba6d470aad7ce6acc0f3d38bcdb4fe0a1`.
- Threshold/config fingerprint:
  `9f5ad746734e9b19fea97aa563f0f2c0db1d62ca842b98e60907db31d264743e`.

The first sandboxed network attempt could not connect and produced a valid
fail-closed `UNAVAILABLE` report with zero observations. It is preserved at
`artifacts/phase9_2_sandbox_failed`; it was not deleted or overwritten. The
network-approved verified artifact is canonical at `artifacts/phase9_2`.

## Coverage and denominator

For every one of 12 symbols on both venues:

- funding: 31 observations (30 settled plus one current indicative),
  classification `COMPLETE` in the returned window;
- OI: 14 observations (13 historical 5m samples plus one current),
  classification `COMPLETE` in the returned window;
- liquidation: 0, `UNAVAILABLE`, because no complete historical denominator
  exists and no parallel live WS collector was started.

Funding expected counts are inferred from the median interval between settled
events within returned data (29 for Binance in this exact returned window and 30
for Bybit). The current indicative point is shown in actual observations but is
not allowed to satisfy a settled-event denominator. OI expected count is the
number of five-minute intervals in the explicitly returned pilot window (13).
Ratios apply only to that window; they are not claims about all exchange history.

## Example point-in-time snapshots

All values below use `as_of=2026-08-18T08:49:37.282496Z` and are descriptions,
not trading signals.

### BTC/USDT

- Aggregate: `NORMAL`, coverage `PARTIAL`, agreement `MIXED`.
- Funding consensus `CONSISTENT`: Binance `0.00006811` (`POSITIVE`, z=0.399),
  Bybit `0.00006125` (`POSITIVE`, z=0.891).
- Binance OI `105799.258 CONTRACTS`; change 5m/15m/60m =
  `-0.1075% / -0.2438% / -0.0944%`.
- Bybit OI `60806.715 BASE_ASSET`; change 5m/15m/60m =
  `-0.0519% / -0.0199% / -0.1494%`.
- Bybit basis `-0.0470%` (`NEUTRAL`); Binance basis unavailable after the spot
  ticker timeout. Leverage stress `NORMAL` on both venues.
- Snapshot fingerprint:
  `129b44ffd673d2305c37fdbbbab8fc8f7ed83cdfbbaf3ad933485a97a2d7376f`.

### ETH/USDT

- Aggregate: `NORMAL/PARTIAL`, agreement `MIXED`.
- Funding consensus `CONSISTENT` at categorical `NEUTRAL`: Binance
  `0.00002117` (z=-0.910), Bybit `-0.00001392` (z=-2.249).
- Binance OI 5m/15m/60m = `+0.1016% / +0.0856% / -0.0161%`;
  Bybit = `+0.1061% / +0.2521% / +0.0689%`.
- Bybit basis `-0.0479%` (`NEUTRAL`); leverage stress `NORMAL`.
- Snapshot fingerprint:
  `31f4901b9f2c0da2a9d6a87631b40a217568b2758221b1efa3b20bf914f45824`.

### SOL/USDT

- Aggregate: `NORMAL/PARTIAL`, agreement `MIXED`.
- Funding is `MIXED`: Binance `-0.00004051` (`NEUTRAL`, z=-0.888),
  Bybit `0.00005725` (`POSITIVE`, z=0.345). This is not a polarity conflict
  because one side is neutral.
- Binance OI 5m/15m/60m = `+0.1881% / +0.1155% / +0.4853%`;
  Bybit = `+0.1049% / +0.2278% / -0.0283%`.
- Bybit basis `-0.0395%` (`NEUTRAL`); leverage stress `NORMAL`.
- Snapshot fingerprint:
  `7d3d0d9d9f63ded0c8b375cf5f595ea335e719f09a66536da90e51b09a20a0f2`.

## Cross-exchange and quality findings

All 12 aggregates were `MIXED`, not `CONFLICT`: some categorical components
differed, but no tested funding/OI/basis pair had directly opposite classified
polarities. All 12 market states were `NORMAL`. This does not prove a stable
market; it describes only the bounded evidence and explicit thresholds.

Quality findings:

- one Binance public spot bulk request timed out, so Binance basis was
  unavailable for all 12 rather than reconstructed from a later price;
- Bybit basis was available for all 12;
- no liquidation history/window evidence was collected, explicitly producing
  `LIQUIDATION_LIVE_WINDOW_UNAVAILABLE` and aggregate `PARTIAL`;
- no invalid negative values, impossible prices, duplicate accepted evidence,
  out-of-order accepted events, unit ambiguity, or future evidence survived
  normalization in the verified pilot.

## Temporal integrity, tests, and checks

Thirty Phase 9.2 tests cover both exchange normalizers, explicit OI units,
liquidation parsing/missing capability, basis/skew, stale/duplicate/out-of-order
data, future and inclusive-boundary behavior, provenance, agreement/conflict,
insufficient data, deterministic metrics and fingerprints, immutable storage,
exchange outage containment, nonblocking readiness, architectural isolation,
and absence of private/signed/order capabilities.

Final result: all 740 repository tests passed. `python -m compileall -q src
scripts tests` passed. The only suite warning was a third-party FastAPI TestClient
deprecation warning.

## Recommendation for Phase 9.3 (not implemented)

Do not connect these fields to live decisions. A separately approved Phase 9.3
should first preregister a research question, frozen feature/threshold versions,
an untouched evaluation period, required coverage, and a policy for historical
liquidation availability. It should analyze context combinations without tuning
on forward Phase 8.6 outcomes and must preserve the spot-first financial path.
