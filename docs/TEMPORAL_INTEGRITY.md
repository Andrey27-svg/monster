# Temporal integrity policy

Policy version: `temporal-integrity-v1`.

Every model-visible `PreparedEvidenceBundle` is frozen, sealed, fingerprinted and
has one UTC `as_of` timestamp. The centralized `TemporalFirewall` runs before
the first provider call and enforces the inclusive invariant
`evidence_available_at <= as_of`. A violation rejects the complete bundle; it is
never silently removed. The rejected research run records zero requests and an
append-only audit event for every evidence item.

Availability rules:

- a closed candle is available at `closed_at`/`close_time`;
- features, scanner, regime, shock, cross-exchange and benchmark inputs inherit
  the latest dependency or venue observation time;
- a live external item uses `observed_at`, not merely `published_at`;
- explicitly marked retrospective research may use `published_at` and never
  presents itself as live knowledge;
- `BACKFILLED` provenance remains backfilled after restart and is invalid in a
  live-knowledge bundle;
- equality with `as_of` is accepted; UTC normalization preserves microseconds.

`PRE_DECISION_EVIDENCE` and `POST_DECISION_OUTCOME` are separate layers. Outcome,
PnL, exit, MAE/MFE, benchmark-return and autopsy-result objects and attributes
are rejected at the agent boundary. Such future data remains available only to
Paper/replay progression, autopsy and evaluation components; it cannot feed the
Bull, Bear, News, Source, Skeptic or Coordinator graph through supported APIs.

The firewall also recalculates evidence IDs, item fingerprints, bundle
fingerprint, serialized size and token estimate. A modified or unsealed bundle
fails closed as `BUNDLE_INTEGRITY_INVALID`.

Audit detail is compact and includes run and bundle identity, `as_of`, evidence
identity/type/availability, validation result, rejection reason, policy version
and fingerprint, violating path/time when applicable, and creation time. It does
not copy full evidence payloads or secrets.

Current model implementations are `DisabledProvider` and
`DeterministicAgentModelProvider` (tests/local diagnostics only). The provider
protocol is pluggable, but no network-backed model implementation, API key or
paid model is connected. Runtime defaults to `disabled`; provider state is
reported separately and never affects financial `/ready`.
