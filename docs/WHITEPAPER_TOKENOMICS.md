# Whitepaper and tokenomics intelligence

A **whitepaper** is an official project document describing intended design and
claims. It is not independent proof. Phase 9.5 stores document metadata,
source reference, publication/observation time, content hash, version and
supersession link—not full copyrighted documents. Structured facts can cover
purpose, architecture, consensus, token role/supply/emission/allocation/vesting,
staking, fees, governance, dependencies, roadmap, security assumptions,
centralization risk and claimed utility.

Every fact has one of `CLAIMED`, `VERIFIED`, `CONTRADICTED`, `OUTDATED` or
`UNKNOWN`. Project-official material is strong evidence that the project made a
claim, but weak evidence that it achieved the claim.

`TokenomicsSnapshot` records supply, inflation/emission, unlocks, insider and
treasury allocation, staking, burn, concentration and circulating ratio as of a
point in time. Conflicting sources force `CONFLICT`; values are not blindly
averaged.

A **token unlock** releases previously locked tokens. `UnlockEvent` stores
amount, percentages of circulating/total supply, recipient category, date,
vesting source, liquidity/daily-volume context and confidence. Fixed
`unlock-risk-v1` thresholds use percentage of circulating supply: below 1%
`LOW`, 1–<5% `MODERATE`, 5–<10% `HIGH`, 10% or more `EXTREME`; missing supply is
`UNKNOWN`. These labels describe supply pressure context and were not optimized
against PnL. They are not BUY/SELL advice.
