# Phase 9.5 Report — On-chain, whale and event intelligence foundation

## Verdict

**DONE as a research foundation. Activation: `CODE_READY_RESTART_REQUIRED`.**
The bounded standalone pilot ran successfully, but production code was not
restarted and migration 0024 was not applied. No Phase 9.5 collector runs in the
application lifespan and no new evidence is connected to live trading.

## Requested final report

1. **Architecture implemented.** `public source -> bounded adapter -> immutable
   normalized evidence -> effective-dated entity mapping -> append-only storage
   -> deterministic as-of derived state -> read-only API/CLI`. The contracts are
   asset/chain generic; only the pilot registry is limited to the current 12.
2. **Source audit.** Completed before adapters; details are in
   `SOURCE_AUDIT_PHASE_9_5.md` and the versioned `SourceAuditRecord` registry.
3. **Free/public sources found.** mempool.space/Esplora, Solana public RPC,
   CoinPaprika Free, DefiLlama public API and Fed/BLS official calendars.
4. **Paid/key sources not activated.** Etherscan (`API_KEY_REQUIRED`), Whale
   Alert (`PAID`) and Tokenomist (`PAID` after trial) remain disabled. No key was
   requested or stored.
5. **Supported chains.** Native bounded pilot: Bitcoin. Solana RPC was audited
   but deliberately not activated because the official public endpoint is not
   intended for production. Ethereum requires a selected/keyed provider for the
   next reviewed step. Generic contracts support arbitrary chain identifiers.
6. **Supported assets.** CoinPaprika token-supply metadata returned valid
   snapshots for BTC, ETH, SOL, BNB, XRP, DOGE, ADA, AVAX, LINK, DOT, LTC and BCH
   (12/12 configured pilot assets). Native on-chain provider support is Bitcoin
   only (1/12); the sampled latest block yielded no output above 10 BTC, so valid
   native observations were 0/12 for that instant.
7. **Unsupported assets.** Native on-chain pilot: ETH, SOL, BNB, XRP, DOGE, ADA,
   AVAX, LINK, DOT, LTC and BCH are explicitly unsupported. This says nothing
   about total crypto-industry coverage.
8. **Address/entity model.** Versioned address, chain, entity ID/name/type,
   source/reference, confidence, effective interval, observed/verified/recorded
   times and correction fingerprint. `UNKNOWN` never becomes `WHALE` implicitly.
9. **Whale model.** Fixed `whale-threshold-v1`, large-transfer counts/notional,
   exchange deposits/withdrawals, explicitly known whale accumulation/
   distribution, dormant activity, concentration/top-entity placeholders,
   coverage, quality, provenance and fingerprint. Thresholds were not PnL-tuned.
10. **Exchange flow model.** Inflow, outflow, exact netflow, interval, exchange,
    coverage/confidence and descriptive flow state; no signal.
11. **Stablecoin flow model.** Mint/burn, exchange flows, bridge flow, supply and
    chain-distribution changes with explicit coverage.
12. **Cross-chain model.** Source/destination chain, bridge/protocol, amount/USD,
    event/observation time and `internal_routing_possible` warning.
13. **Event calendar model.** All requested event types, five lifecycle states,
    expected mechanism/direction and supply/demand context, revisions and
    point-in-time selection.
14. **Official live intelligence design.** Primary transcript/release/calendar
    first, official video metadata second, reputable wire later. No live speech
    transcription or automatic event collector was built.
15. **Influence Map.** Actor categories plus separate popularity, regulatory,
    capital, technical, liquidity and attention mechanisms. No popularity-only
    influence score.
16. **Whitepaper model.** Compact version/hash/source metadata and structured
    facts. Full documents are not stored. Whitepaper content remains a project
    claim, not truth.
17. **Tokenomics model.** Supply/emission/allocation/staking/burn/concentration
    fields, as-of provenance and explicit `CONFLICT` handling without averaging.
18. **Unlock model.** Amount, circulating/total percentages, recipient/date,
    vesting/liquidity context and fixed `unlock-risk-v1`: <1%, 1–<5%, 5–<10%,
    >=10%; missing denominator is `UNKNOWN`.
19. **Point-in-time policy.** An as-of result may use only
    `observed_at <= as_of`. Future block/event/outcome evidence is rejected and
    later labels/revisions cannot leak backward.
20. **Provenance policy.** `LIVE_OBSERVED`, `BACKFILLED` and `RECONSTRUCTED`
    remain distinct, alongside event/publication/block and recording times.
21. **Source reliability.** Fact-specific categories from primary/native through
    analytics/community/social/unknown. Chain existence, identity and intent are
    separate claims.
22. **Storage.** Five compact append-only PostgreSQL tables: normalized evidence,
    entity mappings, influence entities, project documents and source audits.
    UPDATE/DELETE triggers reject mutation. No blockchain mirror or full
    whitepaper archive.
23. **Migration.** Code head `20260820_0024`, explicitly classified
    `NON_FINANCIAL_ADDITIVE_COMPATIBLE_SCHEMA_CHANGE /
    ONCHAIN_EVENT_INTELLIGENCE_RESEARCH_ONLY` for exactly 0023→0024. Unknown
    transitions remain fail-closed and financial/forward fingerprint evidence is
    still mandatory. Real PostgreSQL remains at 0023; migration was not applied.
24. **Estimated volume.** A compact evidence row is expected to be roughly
    1–4 KiB before database/index overhead. At a deliberately capped 1,000
    relevant observations/day this is about 1–4 MiB/day payload (roughly
    0.36–1.46 GiB/year before indexes; plan 2–8 MiB/day including conservative
    overhead). Labels/documents/audits are low-cadence. Retention must be measured
    before any continuous collector. The pilot artifact is 16,188 bytes.
25. **API/CLI.** Added the seven requested GET routes plus status/source audit,
    and `onchain`, `whales`, `events`, `influence`, `tokenomics`, `whitepaper`
    CLI commands. They are read-only. The running old process cannot expose them
    until an operator-controlled migration/restart.
26. **Tests.** 66 Phase 9.5 cases, exceeding the requested 45 areas; full suite
    `1032 passed`, one pre-existing Starlette/httpx deprecation warning. Full
    `compileall` passed.
27. **Pilot runtime.** 2.314 seconds wall time; 12 tokenomics observations; no
    failures. Bitcoin latest-block scan was capped at 25 transactions and found
    no >=10 BTC output.
28. **Resources.** One worker/concurrent request, 14 GET requests, 89,735
    response-body bytes, 0.750 CPU seconds, 3,579,766 peak Python allocated
    bytes. This measures Python allocation, not total OS RSS.
29. **GPU.** Unused and not required.
30. **Production PID.** Before 9352; after 9352.
31. **Restart confirmation.** Monster, Docker and PostgreSQL were not stopped or
    restarted; no second Uvicorn and no port 8000 listener was created.
32. **Decision.** Decision code/policy/fingerprint unchanged; no Phase 9.5 input.
33. **Risk.** Risk code/policy/fingerprint unchanged; no Phase 9.5 input.
34. **Phase 8.6.** Still `COLLECTING`, N=11 completed, 0 open, 11 autopsied.
    Experiment fingerprint remains
    `bc57bb214150cd7a5718ebe907150fe12e32eb606501bfbe669b42231ff89021`.
35. **Baseline.** `baseline-v1` fingerprint remains
    `656b663e53a9dfa4041606648434aab1133168b0d83604cda0040cd229091445`;
    financial config fingerprint remains
    `a414e48889bcedb869566a997ce6e7843756852959fdcc706345757c55b4d59d`.
36. **Activation.** `CODE_READY_RESTART_REQUIRED`; bounded research pilot only.
    Operator must separately review/apply migration 0024 and choose a maintenance
    restart. No continuous Phase 9.5 collector exists yet.
37. **Legal review.** `LEGAL_REVIEW_REQUIRED=NO` for the current private internal
    foundation; `YES` before public/commercial/Telegram activation, personalised
    analytics, provider-data redistribution, wallet-person linkage or AML/user
    account handling.
38. **Legal docs.** Updated `YES`: `LEGAL_RU.md` and
    `PRODUCT_LEGAL_BOUNDARIES.md`.
39. **Legal findings.** Russian crypto rules described by the Bank of Russia are
    scheduled to take effect from 2026-09-01; July 2026 drafts cover organised
    trading/depository and margin/short boundaries. Stablecoin, wallet-person
    linkage, provider licensing, advertising and future sanctions/AML handling
    require re-verification. Monster is not declared “fully compliant”.
40. **Recommendation.** First accumulate prospective, coverage-measured evidence
    with a separately approved low-rate collector and provider/licensing plan;
    do not create a strategy. Define per-chain data-quality acceptance and entity
    attribution governance before any Telegram or financial use.

## Current production observation (not a Phase 9.5 result)

At the final read-only check, Binance and Bybit were connected, candles/features
were fresh and PostgreSQL was available. Production `/ready` was already false
because the existing runtime session is `RECOVERY_REQUIRED` with reconciliation
`CORRUPTED`; compatibility itself is true at DB/runtime revision 0023 and
`new_risk_allowed=false`. Phase 9.5 neither caused nor attempted to repair this
pre-existing financial-runtime state.
