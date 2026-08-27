# Event intelligence

The Phase 9.5 calendar stores structured, revisioned future events: token
unlocks/TGEs, listings, network upgrades/forks/halvings, governance and
tokenomics changes, launches/airdrops, ETF/court/regulatory decisions, FOMC/CPI
and rate decisions, official speeches and material project/government notices.

Each `EventCalendarEntry` keeps event and affected asset/entity/chain identity,
schedule, announcement and observation times, source, confidence, expected
direction/mechanism, supply/demand impact, uncertainty, status and fingerprint.
Statuses are `SCHEDULED`, `CONFIRMED`, `DELAYED`, `CANCELLED` and `COMPLETED`.
A revised schedule appends a record with `supersedes_fingerprint`; an as-of query
selects the latest version Monster had actually observed.

Official transcript or release is preferred, then official stream metadata,
then a reputable wire and only then secondary sources. Phase 9.5 defines the
contract but does not run live speech transcription or an event collector.

## Temporal firewall

`EventImpactObservation` may compare pre/post price, volume, OI, funding,
breadth, whale flow, relative strength, volatility, regime, surprise, pricing-in
and abnormal/benchmark returns. An outcome with `outcome_observed_at` before the
event or after the evidence observation is invalid. Thus later impact cannot
appear in a pre-event research snapshot.

`RealtimeNewsImpact` similarly separates publication from observation and
retains assets/entities, credibility, novelty, directness, expected mechanism
and current confirmation/divergence. Positive text is not a BUY instruction;
news must later be compared with market reaction and alternative explanations.
An LLM, if ever introduced in another reviewed phase, could only interpret
stored evidence and never become market truth.
