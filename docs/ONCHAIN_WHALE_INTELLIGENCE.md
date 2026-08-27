# On-chain and whale intelligence

Phase 9.5 is an isolated research/shadow foundation. It records what a public
source made observable and when Monster observed it. It does not produce orders,
signals or risk decisions.

## Plain-language definitions

A **chain** is a blockchain network such as Bitcoin, Ethereum or Solana.
**On-chain data** is transaction/state evidence published by that network.
A **whale** is an explicitly identified large holder or entity; a large transfer
alone is not proof that a whale owns either address. An **exchange inflow** is a
transfer into an address that was labelled as an exchange at the observation
time; an **outflow** goes the other direction. Unknown addresses remain
`UNKNOWN`. A **cross-chain flow** is a bridge/protocol movement between distinct
networks, but internal bridge routing may not represent economic capital
migration.

## Data path and isolation

```text
bounded public source -> normalize once -> entity mapping as-of observation
                      -> append-only evidence -> compact derived snapshot
                      -> read-only operator API/CLI
```

There is no import/data edge from this branch into Scanner, Decision, Risk,
Paper, execution, baseline-v1 or Phase 8.6. Health is one of `HEALTHY`, `PARTIAL`,
`DEGRADED`, `UNAVAILABLE` and never changes financial readiness.

## Evidence and classification

`OnChainObservation` retains chain, asset/token, transaction hash, block height
and time, observation/recording time, amount, optional conservative USD
estimate, addresses, known entities, direction, source/provenance, confidence,
quality and immutable fingerprint. Entity labels are separately versioned,
effective-dated records. Corrections append a record referencing the old
fingerprint; history is not rewritten.

Classification precedence is bridge, exchange-to-exchange, exchange inflow,
exchange outflow, then wallet-to-wallet. Only an explicit `WHALE` mapping
contributes to known-whale accumulation/distribution. Large-transfer counts use
fixed `whale-threshold-v1` (`USD 1,000,000`) and were not tuned against PnL.

`ExchangeFlowObservation`, `StablecoinCapitalFlow` and
`CrossChainFlowObservation` are normalized contracts, not BUY/SELL states.
Stablecoin issuance or exchange deposits can have several causes. Bridge flows
carry `internal_routing_possible` so they are not over-interpreted.

## Point-in-time and coverage

An as-of query uses only `observed_at <= as_of`. `LIVE_OBSERVED`, `BACKFILLED`
and `RECONSTRUCTED` are distinct. A block/event time in the future is rejected.
Later wallet attribution cannot leak into an earlier snapshot.

The bounded pilot has Bitcoin-native transaction support through public
mempool.space/Esplora only. The other eleven configured assets are explicitly
unsupported for native on-chain observations in this pilot. Separately,
CoinPaprika supplies secondary token-supply metadata for up to the current 12
assets. These denominators describe the configured pilot, not the crypto
industry.

## Storage and resource policy

Monster stores relevant normalized observations and compact source references,
not a blockchain mirror. Five Phase 9.5 tables reject UPDATE/DELETE. The pilot
uses one worker, concurrency one, no retry crawl, at most 25 transactions from
one Bitcoin block, one tokenomics request per configured asset, a 2 MB response
cap and no GPU. No long-running collector starts in application lifespan.

Future Telegram or Mini App code can query accumulated evidence for an asset and
time window instead of re-crawling sources. That future product still requires
security, licensing, privacy and legal review and must preserve uncertainty.
