# Challenge Tape v1

Challenge Tape is an offline, immutable research input. It freezes closed historical
candles, the current `FeatureCalculator` output, current `ScannerService` output,
and an observation of current `baseline-v1` entry eligibility. It is never imported
by live, forward, API startup, Risk, Paper, websocket, or production decision paths.

## Data path and eligibility

The builder uses the existing path without copying formulas:

```text
ReplayMarketDataset.visible_candles(as_of=T, limit=61)
  -> FeatureCalculator.calculate(..., as_of=T, now=T)
  -> ScannerService.scan(batch)
  -> BaselineDecisionPolicy.decide(flat DecisionContext)
  -> canonical ChallengeTapeRow
```

`baseline_entry_eligible` is true exactly when that public policy call returns
`DecisionAction.OPEN_LONG`. The Tape contains the observed action and reason codes.
It has no independent RSI, EMA, confirmation, stop, or scanner entry rule.
Eligibility means only that this flat row met the current policy's conditions for
an entry decision. It is not a trade, BUY recommendation, probability, edge,
expected return, win rate, or evidence of profitability.

`blind_market_eligible` means a closed visible candle and a fresh READY feature
snapshot exist. It does not inspect scanner state. `scanner_conditioned_eligible`
means the same feature readiness plus the existing scanner's `INTERESTING` or
`HIGH_ATTENTION` state. These separate fields permit future blind and
scanner-conditioned candidate subsets. No random selector is implemented here.

## Row schema

Rows contain global sequence; UTC `as_of`; canonical symbol/timeframe; candle open
and close timestamps; Decimal OHLCV, quote volume, trade count and source; complete
current `FeatureValues`; feature state/readiness reasons and `DataQuality`; scanner
state, score, reasons and score components; the two neutral availability flags; and
the baseline eligibility observation/action/reasons.

The Tape deliberately excludes positions, account/equity, Risk requests or
decisions, sizing, executions, costs, PnL, exit state, forward observations/results,
session IDs, database IDs, and live runtime state. Those remain simulation/runtime
derived and cannot safely be frozen as market input.

## Temporal and canonical contract

Rows are ordered `(as_of, symbol.value, sequence)`, with contiguous one-based global
sequence. Symbols are sorted by canonical enum value. Every row requires
`candle_close_time <= as_of`; visible history is requested separately for each
timestamp and bounded to `FeatureCalculator.REQUIRED_CANDLES`. Feature calculation
receives `as_of=T`, and scanner sees only those snapshots. Tests prove a strictly
future candle cannot change earlier rows, while a visible mutation changes dataset
and Tape fingerprints.

Artifacts are directories containing:

- `rows.jsonl`: stream-readable canonical rows;
- `manifest.json`: scientific identities, counts, fingerprints, and explicitly
  non-scientific metadata.

Both files are UTF-8 with explicit LF endings. Keys are sorted and compact. Market
Decimal values serialize through `monster.common.fingerprint.canonical_value` as
exact strings. Existing feature/scanner models calculate in float; the Tape records
their actual output rather than silently changing production formulas.

The content fingerprint is a streaming SHA-256 chain seeded by Tape/schema version
and extended with each canonical row via the common fingerprint utility. It does
not require loading all rows. The scientific manifest fingerprint excludes local
path, runtime duration, build machine and other non-scientific metadata.

## Build and verify

The general CLI accepts offline canonical Candle JSONL and explicit output:

```text
python scripts/challenge_tape.py build --candles candles.jsonl --output tape-v1 \
  --start 2026-07-01T00:00:00+00:00 --end 2026-07-02T00:00:00+00:00 \
  --symbols BTC/USDT SOL/USDT
python scripts/challenge_tape.py verify tape-v1
```

Build refuses any existing output path. Verify is read-only and fail-closed: it
validates manifest/schema, scientific manifest fingerprint, each row schema,
contiguous sequence, UTC temporal safety, order, symbol/timeframe membership,
counts, per-symbol counts, readiness/eligibility counts, and recomputed content
fingerprint. It never repairs, rewrites, captures, or approves an artifact.

The reusable builder accepts the existing `ReplayMarketDataset` protocol. A
streaming SQL dataset can therefore prepare bounded chunks while each timestamp
holds only one 61-candle history per symbol plus one scanner batch. Readers yield
one JSONL row at a time. Future 1k–10k simulations reuse rows without recomputing
features/scanner.

For planning, canonical fixture rows are typically a few kilobytes because they
include complete current feature and quality state. At 3 KiB/row, 1,000,000 rows
are approximately 3 GB on disk before optional external compression. Reader RAM is
O(one row); builder working memory is approximately `symbols × 61 candles` plus the
underlying source's bounded chunk. Measure real JSONL bytes/row before selecting a
large research period.

## Manifest and percentages

The manifest records Tape/schema/eligibility versions, source identity, UTC period,
canonical universe/timeframe, total/per-symbol rows, source candle count,
feature/scanner ready counts, baseline eligible and invalid/missing counts, dataset,
feature, scanner, eligibility, schema, content and scientific-manifest fingerprints.

Summary percentages always expose numerator, total-row denominator and percentage.
For example, `eligible 2/134` means only two Tape rows met the eligibility contract.
It does not mean two trades, a win rate, chance of profit, expected return, or a
percentage of the global crypto market. Feature/scanner-ready percentages mean only
row-level pipeline readiness. Invalid/missing percentage means rows where features
or scanner were unavailable, not corrupted market share.

Future Research Trial Ledger integration can preregister the Tape content/dataset/
schema/eligibility/feature/scanner fingerprints, period and universe. No ledger or
forward integration is performed by v1.
