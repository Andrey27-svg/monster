# Experience Memory

Experience Memory is immutable descriptive memory, not learning. One
`ExperienceRecord` is created per autopsy revision and references the compact
evidence instead of copying candles or articles.

It records outcome, process quality, primary/secondary attribution, multi-label
experience categories, categorical evidence strength, Regime/Shock at entry,
entry/execution/information observations, known events, post-entry surprises,
uncertainties, protocol/taxonomy versions and fingerprints.

Taxonomy `experience-taxonomy-v1` supports systemic movement, late entry, false
breakout, excessive costs, asset/exchange/liquidity events, regime/shock,
ordinary wins/losses, lucky/unlucky external events, process/data issues and
`UNKNOWN`. Labels are deliberately non-exclusive.

Aggregate reads expose:

- sample size and UNKNOWN rate;
- label, attribution, process and outcome counts;
- average net PnL grouped by attribution;
- Regime/Shock filters.

These are descriptive statistics. Small counts cannot justify a strategy claim,
source-trust change, symbol ban, threshold adjustment, Risk change, population
fitness, or automatic promotion. There is no write edge from Experience Memory
to Features, Scanner, Decision, Risk, Paper, source reliability or configuration.

Future consumers may receive only a bounded `AutopsyEvidenceBundle`: thesis,
timeline, market/event evidence, competing hypotheses, explicit unknowns and
provenance IDs. It grants neither unrestricted database nor web access. Phase 9
agents and learning are not implemented.

