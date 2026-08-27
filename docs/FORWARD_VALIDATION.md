# Forward validation lifecycle

## Exact enrollment point

The only eligible entry boundary is a successfully persisted live Paper
`OPEN_LONG` fill after its Risk reservation has become `EXECUTED`. Phase 8.6
observes that durable outcome; it does not call Decision, request risk, or execute
Paper orders.

At that boundary the coordinator verifies the sealed experiment fingerprints and
links the fill to its `baseline-v1` Decision audit, thesis, Risk approval, account,
symbol, runtime session and execution source. It then persists one immutable
`ForwardEntrySnapshot` and one content-addressed enrollment before the trade can
be reported as enrolled. The snapshot uses the original Decision input plus only
Regime/Shock, cross-exchange and `MONSTER_KNOWN_AT_TIME` intelligence whose
timestamps are not later than the fill.

If a crash occurs after the financial fill but before enrollment, restart scans
durable fills from `created_at` onward and reconstructs the same bounded `as_of`
snapshot. It never uses a current cache or later publication as entry knowledge.
The recovered snapshot is marked as recovered; it cannot replace an existing
snapshot. Equal identities are idempotent.

Pre-seal fills, replay/synthetic/manual-test sources, missing baseline/Risk
linkage, config mismatch and critical entry-evidence failure are retained as
excluded candidates with frozen reason codes. A loss, missing relevant news or an
unusual outcome is not an exclusion reason.

## Exit and autopsy

Partial closes keep the enrollment open. When the authoritative Paper position is
`CLOSED`, one immutable result references all fills and exact financial values and
makes the trade `READY_FOR_AUTOPSY`. A bounded worker runs Phase 8.5 in
`LIVE_KNOWLEDGE`; failure remains visible and restart retries it. A later
`RETROSPECTIVE_RESEARCH` revision is separate and cannot replace the live result.

The dependency direction is strictly observational:

```text
Decision -> Risk -> Paper fill/position
                         |
                         v
       Forward enrollment + entry-known snapshot
                         |
        closed result -> LIVE autopsy -> experience
                         |
             interim report / bounded export
```

There is no edge from forward validation back into Features, Scanner, Decision,
Risk, Paper, source reliability or configuration.

