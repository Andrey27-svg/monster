# Influence Map

`InfluenceEntity` is a versioned research description of an actor related to an
asset or chain. Supported categories cover government officials, regulators,
central banks, exchanges/executives, ETF providers, funds, market makers,
miners, stablecoin issuers, foundations, developers, custodians, public
companies, explicitly supported whales and demonstrated influencers.

Influence mechanisms remain separate:

- `POPULARITY` — audience reach;
- `REGULATORY_POWER` — formal rule/enforcement authority;
- `CAPITAL_POWER` — ability to deploy material capital;
- `TECHNICAL_CONTROL` — protocol/software control;
- `LIQUIDITY_POWER` — control over venues/liquidity;
- `MARKET_ATTENTION` — demonstrated ability to focus attention.

Popularity never implies regulatory or capital power. The model stores
jurisdiction, related assets/chains, mechanism, historical relevance, source,
confidence, observed/verified time and a fingerprint. Revisions append rather
than overwrite. Public wallet activity cannot by itself identify a natural
person or support accusations of manipulation.

Phase 9.5 provides the model, repository and read-only endpoint; it does not
calculate an influence score or connect influence evidence to trading.
