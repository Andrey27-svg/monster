# Market expansion / pump detector v1

`pump-detector-v1.0.0` is deterministic, symmetric for up/down moves and
RESEARCH/SHADOW ONLY. It produces no intent, order or recommendation. A pump
state, baseline entry and Risk approval are three independent decisions.

The detector consumes only normalized, closed 1m candles with `close_time` and
`event_time <= as_of`. Direct future input is rejected; historical replay first
filters to point-in-time evidence. It requires 61 contiguous candles for at least
two thirds of the configured universe. Basic operation uses 1m/5m/15m/60m
returns, acceleration, volume ratio/z-score, realized-volatility and ATR
expansion, 20-candle high/low breakout, short-trend participation, breadth,
BTC/ETH confirmation and cross-asset synchronization. Cross-exchange,
derivatives, regime and shock are optional and explicitly unavailable when not
supplied.

The preregistered v1 hierarchy is `NONE`, `EARLY_EXPANSION`, `BROAD_MOVE`,
`STRONG_PUMP`, `EXTREME_PUMP`, `REVERSAL_RISK`, `UNKNOWN_DATA`, with direction
`UP`, `DOWN` or `MIXED`. Fixed v1 thresholds are deliberately not tuned on the
August 19 event. A single-asset spike can be EARLY but cannot be BROAD/STRONG.
Every event is immutable and contains leaders, participants, configured and
eligible denominators, breadth fraction/percent, anchor/median returns,
volume/volatility expansion, optional context, evidence IDs, latency and a
fingerprint.

## Bounded August 19 case study

The saved artifact `artifacts/phase9_5_1/aug19_pump_case_study.json` uses unsigned
public Binance Spot 1m klines for the configured 12 symbols, 13:00–21:00 UTC.
No production process, key or private endpoint was used.

- first broad UP state: 14:57 UTC, 7/12 participants;
- first STRONG UP state: 15:06 UTC;
- its v1 onset estimate: 15:01 UTC, so reported detection latency is 300 seconds;
- STRONG event participants: 8/12; leaders ETH, SOL and XRP;
- state-minutes: NONE 340, EARLY 96, BROAD 36, STRONG 8, REVERSAL_RISK 1.
- a separate STRONG UP transition occurred at 20:52 UTC with 9/12 participants;
  it is after the last confirmed production candle and therefore cannot be
  claimed as seen by the stale runtime.

The onset is a detector estimate, not “objective truth”. No independent
preregistered post-event labeling protocol exists yet, so precision/recall and
false-positive/negative rates are `NOT_ESTIMABLE`, rather than fabricated.
Synthetic calm, normal, single-spike, broad rally, broad dump, reversal, gapped
and future-evidence cases are deterministic tests. EARLY is intentionally
sensitive and noisy; only 8 of 481 minutes were STRONG. That is an operational
concern to validate on a preregistered multi-period corpus, not permission to
tune on this event.

Previously confirmed production evidence ends at the closed candle around
18:12:59.999Z during the incident. Binance history after that proves what the
market did, not what the runtime saw. Actual Scanner/baseline/Risk timestamps
cannot be reconstructed while PostgreSQL evidence is unavailable.
