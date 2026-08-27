# Point-in-Time Market Universe

Phase 9.1 is a research-only evidence layer. It answers which venue instruments
were available at a UTC instant without connecting the answer to Scanner,
Decision, Risk, Paper, execution, or the frozen Phase 8.6 cohort.

## Point-in-time contract

`KNOWN_AT_TIME` admits an event only when `effective_at`, `observed_at`, and
`recorded_at` are all less than or equal to `as_of`. `VALIDATED_HISTORICAL`
admits later-observed evidence only with explicit validated-history or fixture
provenance; `effective_at <= as_of` still holds. Listing/trading start is
inclusive. Delisting/trading end is exclusive. Sub-second precision is kept.
All timestamps are timezone-aware and normalized to UTC.

Policy `point-in-time-universe-v1`, its reproducible fingerprint, and the
derived snapshot fingerprint are returned in each snapshot. Future lifecycle
records cannot affect an earlier snapshot.

## Identity, lifecycle, and eligibility

`asset_id` is immutable and independent of ticker text. Symbol history supports
rename, redenomination, token swap, contract migration, and chain migration.
Venue instruments are separate. Equal tickers do not merge assets; cross-venue
intersection requires a proven shared `asset_id`.

Lifecycle states are `UNKNOWN`, `ANNOUNCED`, `LISTED`, `TRADING`, `SUSPENDED`,
`DELISTING_ANNOUNCED`, `DELISTED`, and `INACTIVE`. Simultaneous contradictory
evidence yields `CONFLICT`, never an arbitrary winner. Missing timestamps remain
missing and lower coverage.

Research eligibility is separate from listing. Phase 9.1 evaluates SPOT only.
`TRADING` plus proven price, volume, candle, minimum-history and liquidity
evidence, with no critical gaps, is `ELIGIBLE`. Missing evidence is
`INSUFFICIENT_DATA`; known rejection is `INELIGIBLE`; conflict is `UNKNOWN`.
No liquidity threshold was invented. Quote assets are labels; USDT is not USD.

## Sources and limitations

`UniverseMetadataProvider` has public Binance and Bybit SPOT implementations.
They issue one bounded GET, use no keys/private endpoints, and do not run
automatically in production. Current `exchangeInfo` / `instruments-info`
responses do not prove complete historical listing/delisting coverage, so they
are always `PARTIAL`. Provider failure is explicit `UNAVAILABLE`. Historical
logic is verified with deterministic lifecycle fixtures until an authoritative
historical source is separately approved.

## Storage, API, and CLI

Migration `20260817_0021` adds four immutable relations:
`universe_assets`, `universe_venue_instruments`,
`universe_lifecycle_events`, and `universe_symbol_history`. Snapshots and audits
are reconstructed, not stored. Only exact migration `0020 -> 0021` is registered
as non-financial additive; unknown transitions stay fail-closed.

Read-only routes are `GET /research/universe`, `GET /research/universe/current`
(bounded transient public fetch, no database write), and
`GET /research/universe/audit`. After migration and a normal operator-controlled
deployment:

```powershell
.\monster.cmd universe --as-of 2024-03-01T12:00:00Z --venue BINANCE --quote USDT
.\monster.cmd universe-audit --as-of 2024-03-01T12:00:00Z --json
```

Phase 9.1 does not import a broad historical dataset, tune a strategy, add
derivatives trading, change the live 12 symbols, or feed research eligibility
into trading.
