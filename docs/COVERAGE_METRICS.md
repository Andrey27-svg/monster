# Coverage metrics and denominators

Coverage percentages are evidence-specific. They are not interchangeable and
none means complete exchange-history or total-crypto-market coverage.

| Metric | Numerator | Denominator | Evidence |
|---|---:|---:|---|
| `LIVE_COVERAGE_EXPERIMENT_CALENDAR` | seconds bracketed by forward `RUNTIME_LIVE_STARTED/OFFLINE` audits | seconds from experiment seal/start to report `as_of` | forward audit events |
| `LIVE_COVERAGE_RECORDED_RUNTIME` | union of `LIVE` intervals reconstructed from runtime transitions | calendar seconds in selected operator window | runtime sessions and transitions |
| `DECISION_COVERAGE_LIVE_SYMBOL_MINUTES` | distinct configured-symbol evaluations in eligible LIVE minute buckets | eligible LIVE minutes × configured symbols | immutable decision audits |
| `MARKET_DATA_COVERAGE` | closed, usable symbol-minutes | expected configured symbol-minutes in an explicitly named window | candle/provenance evidence |

The historical forward values `234464 / 790957 * 100` equal
`29.643078%`. The CLI value `13.70%` came from the separate runtime
session/transition reconstruction and a different denominator. The old UI used
the same label, “Live coverage”, for both. Phase 9.5.1 exposes metric name,
numerator, denominator, formula, included/excluded states, time window, scope,
unit and caveat through `GET /operator/coverage-explain` and
`monster.cmd coverage-explain`.

Decision coverage is observed live decision symbol-minutes divided by expected
eligible live symbol-minutes. It is not win rate, trade coverage, exchange
coverage or market share. Breadth denominators similarly refer to the configured
12-symbol universe, not all crypto assets.

Financial return fields now have explicit units:

- `return_fraction = net_pnl_rub / starting_equity_rub`;
- `return_percent = return_fraction * 100`;
- deprecated `return_pct` remains a fraction for backward compatibility;
- drawdown has explicit `max_drawdown_fraction` and `max_drawdown_percent`.

For the supplied snapshot, `2.5271928336 / 1000 = 0.0025271928336` fraction,
which is `0.25271928336%`.
