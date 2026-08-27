# Decimal financial policy

Phase 9.5.1B defines explicit Decimal domains. There is no global epsilon and
no float arithmetic in financial quantity normalization.

## Why the historical `-1E-18` appeared

`paper_positions.quantity` and transaction quantities are PostgreSQL
`NUMERIC(38,18)`. The legacy close path calculated a half quantity with 19
fractional digits, then persisted the exit and the independently calculated
remaining position. PostgreSQL rounded both values to scale 18. For SOL:

```text
entry                         0.015407853402647953
exact entry * 0.5             0.0077039267013239765
stored first exit             0.007703926701323977
stored remaining/final exit   0.007703926701323977
entry - first exit            0.007703926701323976
previous result - final exit -0.000000000000000001
```

BTC follows the same path:

```text
entry                         0.000018399737987731
exact entry * 0.5             0.0000091998689938655
stored first exit             0.000009199868993866
stored remaining/final exit   0.000009199868993866
residual                     -0.000000000000000001
```

Python's active Decimal context is precision 28 with `ROUND_HALF_EVEN`, but the
observed tie rounding is the PostgreSQL `NUMERIC(38,18)` cast at persistence.
This is Decimal/storage quantization, not binary floating point.

## Domains

- Paper accounting quantity quantum: `1E-18`, matching `NUMERIC(38,18)`.
- Exchange-bound quantity: additionally validated against the Binance Spot
  `LOT_SIZE.stepSize` for the instrument.
- Price and stored money scale: `1E-18`; this hotfix does not re-round historical
  prices or money.
- Economic materiality guard: half a RUB kopeck, `0.005 RUB`.
- Canonical zero: lexical `Decimal("0")` inside the application. PostgreSQL may
  reload it as `0E-18`; the repository canonicalizes that representation.

Paper simulation quantities are accounting quantities, not exchange orders.
Changing them wholesale to current venue lots would change the frozen financial
model. Venue metadata is therefore used as a safety bound and for actual
exchange-bound validation, while accounting persistence uses scale 18.

## New-write policy

`normalize_accounting_quantity` applies `ROUND_DOWN` to a non-negative
calculated quantity before persistence. `ROUND_DOWN` is deliberate: a sell
quantity cannot become larger and create an oversell. Repository boundaries
reject negative or off-`1E-18` quantities. Partial closes use the normalized
quantity; a proven full close uses the exact stored remaining quantity. The
remaining state is then an exact canonical zero.

State invariants are:

- open or partially closed: quantity greater than zero;
- closed: quantity exactly zero;
- a close quantity may not exceed the locked open quantity;
- rejected fills do not move quantity or money.

## Historical residual classification

For one stored entry and `N` independently stored exits, each `NUMERIC(38,18)`
term can differ from its exact pre-storage value by at most `q/2`, where
`q = 1E-18`. The conservative reconstruction bound is therefore:

```text
B_storage = (N + 1) * q / 2
B_collapse = min(B_storage, instrument_step / 2)
```

A nonzero residual is `VALID_QUANTIZED_ZERO` only when all of these are proven:

1. a full close is present;
2. every stored term is on the accounting quantum;
3. `abs(residual) <= B_collapse`;
4. instrument metadata is known;
5. its diagnostic notional is at most `0.005 RUB`.

Otherwise positive residue remains `VALID_POSITIVE_REMAINDER`; negative residue
is `INVALID_NEGATIVE_REMAINDER`; unknown metadata is `UNKNOWN_METADATA`; and an
off-domain value is `INVALID_OFF_STEP_QUANTITY`. A material oversell such as
entry `1.000`, exits `1.010`, step `0.001` is therefore rejected, never turned
into zero. Half an instrument step alone is intentionally insufficient.

## Metadata

The versioned local snapshot in `monster.financial.instrument_metadata` records
public Binance Spot `exchangeInfo` observed on 2026-08-21. BTC/USDT step is
`0.00001`; SOL/USDT step is `0.001`; both have base precision 8 and minimum
notional 5 USDT. The existing public universe provider now retains these fields
for future point-in-time observations. Metadata is never fetched implicitly by
the financial path; missing metadata fails closed.

