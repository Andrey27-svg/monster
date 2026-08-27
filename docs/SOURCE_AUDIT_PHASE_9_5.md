# Phase 9.5 source audit

Checked 2026-08-20 before provider implementation. No paid provider or private
credential was activated. Provider limits and licences can change and must be
rechecked before a public/commercial product.

| Provider | Access | Coverage/use | Real-time/history | Published limits/cost | Phase 9.5 decision |
|---|---|---|---|---|---|
| mempool.space / Esplora | `FREE_PUBLIC` | Bitcoin native blocks/transactions | Tip polling and chain history | Public-instance fair use; open-source implementation | Bounded pilot: one block, max 25 tx |
| Solana public mainnet RPC | `FREE_WITH_RATE_LIMIT` | Solana native RPC | Node-dependent | 100 req/10s/IP, 40/method, 40 concurrent; official docs say not for production | Contract only; not activated |
| CoinPaprika Free | `FREE_WITH_RATE_LIMIT` | Secondary supply metadata for current pilot assets | Up to 10-minute updates; Free daily history up to one year | 20,000 calls/month; plan/licensing limits | Bounded 12-request pilot only |
| DefiLlama | `FREE_PUBLIC` plus paid offerings | Protocol/TVL analytics, not verified wallet attribution | Endpoint/dataset dependent | Public endpoints plus Pro/API datasets | Audited; not activated |
| Federal Reserve / BLS | `FREE_PUBLIC` | Primary FOMC/CPI schedules/releases | Published and revisioned calendars | Bounded ordinary website access | Event contract/design only |
| Etherscan | `API_KEY_REQUIRED` | Ethereum/indexed chain data | API polling/history | Free tier publishes 3 calls/s and 100k/day for selected chains | Not activated; no key requested |
| Whale Alert | `PAID` | Multi-chain alerts and entity attribution | Plan dependent | Paid plans/API key | Not activated |
| Tokenomist | `PAID` after limited trial | Unlock/tokenomics schedules | Plan dependent | 120 req/min published; licence/redistribution constraints | Not activated |

Reliability is fact-specific. Native chain data is strong for transaction
existence but does not prove entity identity or economic intent. An official
project document is strong for “the project claims X”, not for “X is true”. An
official calendar is strong for its current schedule, not for market direction.
Analytics-provider labels and supply values remain secondary evidence with
confidence and conflict handling.

Point-in-time usefulness requires storing the source event/publication time,
Monster `observed_at`, `recorded_at`, source reference and provenance mode.
Backfilled records remain `BACKFILLED` or `RECONSTRUCTED`; they never pose as
live knowledge.

Sources: [Solana clusters](https://solana.com/docs/references/clusters),
[mempool project/API](https://github.com/mempool/mempool),
[CoinPaprika pricing](https://coinpaprika.com/api/pricing/),
[CoinPaprika API terms](https://coinpaprika.com/api-terms-of-use/),
[DefiLlama API](https://defillama.com/docs/api),
[Etherscan limits](https://docs.etherscan.io/resources/rate-limits),
[Whale Alert pricing](https://developer.whale-alert.io/pricing.html),
[Tokenomist API](https://docs.tokenomist.ai/api-documents/introduction),
[Federal Reserve FOMC calendar](https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm),
[BLS CPI schedule](https://www.bls.gov/schedule/news_release/cpi.htm).
