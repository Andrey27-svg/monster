# Baseline Parity Harness v1

This offline harness freezes the current financial behavior of `baseline-v1`. It
does not improve the strategy and is not part of live or forward startup. A future
research trial can run `python scripts/baseline_parity.py verify` and require its
`PASS` result before starting.

## Architecture

The decision contract calls the existing `BaselineDecisionPolicy` with nine
deterministic, UTC-aware contexts. The end-to-end fixture uses the public replay
and service seams:

`synthetic closed candles -> FeatureCalculator -> ScannerService ->
DecisionReplayRunner -> BaselineDecisionPolicy -> RiskPolicy ->
CandleHistoricalExecutionModel -> InMemoryPaperRepository`.

The observer captures repository/account state before and after each decision. No
production financial module was refactored. The fixture is local, small, and has
no production database, forward result, private API, network, or wall-clock input.

The baseline's flat/no-signal production action is `NO_ACTION`, not `HOLD`; the
contract preserves that exact existing semantic rather than relabeling it.

## Semantic trace

Included fields are: UTC `as_of`, symbol, chronological order, source candle close,
position state before/after, action, sorted reasons, exit fraction, stop, target,
invalidation/max hold, confidence/version, Risk status and financially relevant
request/assessment values, execution side/quantity/market and execution price,
fee, spread and slippage costs, execution source/snapshot, cash/equity, realized
gross/net fill PnL, exit reason and execution status. Decimal values are canonical
decimal strings and are never converted to binary float by the parity layer.

Excluded fields are random/deterministic UUIDs, database keys, session/account/
position/thesis/transaction IDs, wall-clock runtime, process and hardware telemetry,
local paths, log text and JSON formatting. Dictionary order is canonical; events
are explicitly ordered by `(as_of, symbol, event_order)`.

## Golden contract

`tests/fixtures/baseline_parity/baseline-v1.json` is version controlled. Normal
pytest and `verify` only compare and fail closed; they never write it. To propose a
new artifact, capture to a new non-existing review file:

```text
python scripts/baseline_parity.py capture --output artifacts/baseline-v1-candidate.json
```

Capture refuses to overwrite any file and never discovers or changes the committed
golden. Replacing the golden is a separate, financially significant reviewed action.

## Coverage

| Component | Covered? | How verified |
|---|---:|---|
| Baseline entry | YES | Decision contract and real replay service path |
| Baseline exit | YES | Decision contract and evaluation-end replay close |
| Partial exit | PARTIAL | Exact decision/fraction contract; fixture coverage depends on observed path |
| Stop | YES | Exact decision contract |
| Take profit | YES | Exact +2R decision contract |
| Max hold | YES | Exact decision contract |
| Opposite structure | YES | Exact decision contract |
| Risk approval | YES | End-to-end RiskDecision trace |
| Risk reduction | YES when fixture limits reduce | Status and approved notional traced; mutation tests protect it |
| Risk rejection | GAP | Existing Risk tests cover it; small successful financial fixture does not reject |
| Position sizing | YES | Risk calculated size plus executed quantity |
| Execution price | YES | Historical execution fill and mutation test |
| Fees | YES | Fill, summary, and mutation test |
| Spread/slippage semantics | YES | Existing separate cost fields and execution assumption fingerprint |
| Cash mutation | YES | Fill balances and account after each event |
| Position mutation | YES | Normalized before/after states |
| Gross PnL | YES | Close-fill realized gross PnL and summary |
| Net PnL | YES | Gross less all fees in final summary |
| Turnover | YES | Sum of executed price × quantity × FX |
| Final account state | YES | Final cash and equity fingerprints |

Coverage gaps are stated rather than synthesized. Historical execution remains the
existing conservative OHLCV approximation, not order-book reconstruction. Fill-level
net PnL is gross close PnL less that fill's fee; the final summary correctly subtracts
all entry and exit fees. Scanner state is attention, not trade direction.

## Review safeguards

Mutation tests change one fee, spread cost, execution price, quantity, stop, target,
partial fraction, exit action, or reason and prove the semantic fingerprint changes.
Nonsemantic wrapper formatting/path/runtime/UUID data is outside the fingerprint.
Temporal tests require aware UTC timestamps, source candle close at or before
decision time, deterministic ordering, and prefix stability under a future-candle
mutation. An isolation test prevents imports from API, live/forward, decision, risk,
or runtime packages.
