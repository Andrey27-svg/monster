# Phase 6.7A — compact immutable decision audit & archival

Date: 2026-08-10/11. Phase 6.75 was not started. `baseline-v1`, Risk Engine,
Features, Scanner, execution assumptions, thresholds and historical source semantics
were not changed.

## Measured legacy audit

The reference Phase 6.7 12-symbol × 1d account contains 17,280 rows. Read-only
measurement before designing the compact schema found:

| Field | Total bytes | Average/decision |
|---|---:|---:|
| complete legacy row (logical) | 41,330,808 | 2,391.83 |
| `decision_payload` | 36,096,333 | 2,088.91 |
| expanded `input_snapshot` | 43,706,243 | 2,529.30 |
| FeatureSnapshot | 32,278,070 | 1,867.94 |
| policy/config | 14,256,000 | 825.00 |
| Scanner result | 6,541,453 | 378.56 |
| reasons | 522,877 | 30.26 |

There was one unique policy payload repeated 17,280 times. The measured physical
increment was 57.34 MiB, approximately 3,479 bytes/decision. Policy/config and common
market input across PopulationMembers were therefore the first normalization targets.
The original JSON was not deleted or rewritten.

## Compact schema

Alembic revisions `20260810_0010`–`0012` introduce:

- `decision_audits compact-v1`: identity, query fields, reason codes, exact input
  fingerprint, Feature/Scanner fingerprints and content-address references;
- `decision_audit_payloads`: canonical, deterministic gzip-6 `POLICY` and
  `MARKET_INPUT` blocks with a semantic SHA-256 primary key;
- `decision_audit_contexts`: account → experiment/run/member, strategy config,
  dataset and DatasetManifest linkage;
- `decision_audit_outcomes`: insert-only Risk/execution/fill linkage plus exact
  compressed outcome payload;
- `decision_audit_corrections`: append-only explicit correction chain.

The compact decision context retains exact Decimal output values as strings, while SQL
numeric columns remain an efficient query projection. On read, payload type/version,
content fingerprints, Feature/Scanner fingerprints, context fingerprint and original
`decision_input_fingerprint` are all recalculated. A mismatch fails closed.

PostgreSQL triggers reject UPDATE/DELETE for compact decisions and every normalized
audit table. DELETE of legacy decisions is also rejected. The one compatibility
exception is the pre-6.7A legacy outcome UPDATE path. A compact fill without a linked
RiskDecision is rejected. Identical outcome retries are idempotent; a conflicting
outcome is rejected.

`decision_payload` for compact rows is SQL NULL. Legacy JSON rows continue to use the
old reader. The redundant single-column `decision_id` index was removed because the
composite primary key already begins with `decision_id`.

## Tiers and reconstruction

All actions, including NO_ACTION, WATCH, HOLD and losing trades, use Tier 1 persistent
identity/reasons/fingerprints. Full exact Feature/Scanner input is preserved in shared
content-address storage for every decision, not only winners. Executable decisions add
Tier 2 immutable Risk/execution outcome. Thesis → decisions → Risk → fills/position →
trade result forms Tier 3 through existing durable IDs.

After a process restart, `SQLAlchemyDecisionRepository` joins the compact row, account
context, market/policy payload and outcome. It reconstructs the original Pydantic
`DecisionAuditRecord`, rechecks the original input fingerprint and exposes the public
`DecisionHistoryItem`. Dataset and DatasetManifest fingerprints make the historical
market source independently identifiable. The real read model reconstructed a
NO_ACTION decision after restart with its symbol, rationale, dataset/manifest/config
and integrity state. The real immutability trigger rejected a direct UPDATE.

## Archive

Cold format is deterministic canonical NDJSON inside gzip (`mtime=0`, compression 6),
plus a canonical JSON manifest. Each row contains the complete reconstructed decision,
experiment/run/member/account linkage and public lifecycle projection. Ordering is
`run order → as_of → symbol → decision_id`.

The manifest records schema version, experiment/result fingerprint, run/row counts,
uncompressed/compressed bytes, records SHA-256 and archive SHA-256. Verification reads
the whole stream, checks every model/link and maintains a bounded deterministic sample.
A corrupt byte is rejected. Creation is refused for active experiments and existing
archive paths. Archive creation never deletes hot history.

The completed 12×1d archive contains 17,280 rows, 87,194,930 uncompressed bytes and
9,378,461 compressed bytes (8.94 MiB, 543 bytes/decision). Verification passed with
archive SHA-256 `e02978dc7398d4dfdf885a79ceed43b4a531d5d0c5924fef2b0abf8187e43f0e`.

The full 30d archive was also created and independently re-read: 518,400 rows,
2,618,978,035 uncompressed bytes and 282,252,555 compressed bytes (269.18 MiB,
approximately 544 bytes/decision). Verification passed with records fingerprint
`09b1f1619dd8090b7103ab3838eb99b5a6b53a0b2860f2868e8447e3db988bd7` and archive
SHA-256 `5861354cf5dc5fd303103037983f8679fd2ce8e32d6f0261721c0011b475e2e4`.

## 12 symbols × 1 day before/after

The compact run completed 1,440 synchronized steps and 17,280 decisions in 538.9 s,
peak RSS 329.72 MiB, one worker, integrity VALID. It reproduced the reference financial
result exactly:

- ending equity: `999.153089731803590231 RUB`;
- net PnL: `-0.846910268196409769 RUB`;
- one losing ADA/USDT trade;
- fees: `0.199352442173977568 RUB`;
- max drawdown: `0.0895969413%`;
- decisions: 17,192 NO_ACTION, 29 WATCH, 57 HOLD, 1 OPEN_LONG, 1 CLOSE;
- Risk approved/reduced/rejected: 2/0/0.

Measured logical compact data is 34,706,878 bytes (2,008.5 bytes/decision). Measured
physical hot growth before removal of the redundant index is 43.87 MiB (2,662
bytes/decision), versus 57.34 MiB (3,479 bytes/decision): 23.5% less physical growth.
The content-address model has a larger benefit for populations because market/policy
payloads do not multiply by member count.

## Resource model and preflight

The governor uses the measured value plus margin: 3,072 hot bytes/decision and 640 cold
bytes/decision. Limits are independent: 2,048 MiB hot DB, 512 MiB cold archive, 100
rows/300 KiB write buffer, and 10,240 MiB minimum free disk reserve. Default/max workers
remain 1/2; no GPU or member processes are used.

| Horizon | Decisions | Conservative hot | Conservative cold | Preflight |
|---|---:|---:|---:|---|
| 7d | 120,960 | 354.38 MiB | 73.83 MiB | SAFE |
| 30d | 518,400 | 1,518.75 MiB | 316.41 MiB | SAFE |
| 90d | 1,555,200 | 4,556.25 MiB | 949.22 MiB | BLOCKED |

The 30d run was started only after this check with about 48.5 GiB free. The 90d case is
blocked by both hot and cold limits and also lacks the requested full history margin.

## Full 12 symbols × 30 days

The safe run was executed, not projected. Experiment
`af5ff821-2ab2-562c-80a8-cb1842cd4530` completed 43,200 synchronized market steps and
518,400 decisions in 19,694.2 seconds (5h 28m 14s), one worker. Integrity is VALID,
peak RSS was 431.59 MiB and final free disk was 45.37 GiB, leaving more than 35 GiB
above the configured reserve.

- ending equity: `951.937475583596683306 RUB`;
- net PnL: `-48.062524416403316694 RUB`;
- percentage return: `-4.8062524416403316694%`;
- gross realized PnL at modeled execution prices, before fees:
  `-26.591895750617604034 RUB`;
- trades: 115 (38 wins / 77 losses), win rate 33.04%;
- gross profit/loss: `21.664155375985610773` / `48.256051126603214807 RUB`;
- fees: `21.470628665787094066 RUB`;
- spread/slippage: `21.470623544514887976 RUB`;
- total execution costs: `42.941252210301982042 RUB`;
- turnover: `21,470.62866578709544449299645 RUB`;
- gross expectancy: `-0.2312338760923269916 RUB/trade`;
- net expectancy after fees: `-0.417934994925246232 RUB/trade`;
- average win/loss: `0.570109351999621336` / `-0.626701962683158634 RUB`;
- largest win/loss: `1.700362792677338141` / `-1.579784352345351403 RUB`;
- profit factor: `0.448941736221808612`;
- max drawdown: 4.8777%;
- average drawdown: `25.377661934276679558 RUB`, observed recovery time `7m`;
- exposure: 5.0255%;
- average/median holding time: `25m 17.73913s` / `17m`;
- decisions: 513,257 NO_ACTION, 2,118 WATCH, 2,761 HOLD, 116 OPEN_LONG,
  33 PARTIAL_CLOSE and 115 CLOSE;
- Risk approved/reduced/rejected: 150/113/1.

Controls make the economic result explicit. Equal-weight buy-and-hold, using the same
configured execution costs, ended at `1,015.772296716354876026 RUB` (`+1.5772296716%`).
The no-trade control remained at `1,000 RUB`. The strategy therefore underperformed
buy-and-hold by `63.834821132758192720 RUB` and cash by `48.062524416403316694 RUB`.
Spread/slippage is already embedded in realized PnL through modeled execution prices;
fees are then deducted to obtain net PnL. The combined friction figure must therefore
not be subtracted from the reported gross PnL a second time.

Closed-trade attribution by symbol is:

| Symbol | Trades | Realized PnL before fees, RUB | Fees, RUB | Net PnL, RUB |
|---|---:|---:|---:|---:|
| ADA/USDT | 51 | -10.787128 | 9.818135 | -20.605263 |
| AVAX/USDT | 13 | -3.061383 | 2.534193 | -5.595576 |
| BCH/USDT | 7 | -3.792526 | 1.369907 | -5.162433 |
| BTC/USDT | 1 | -0.356590 | 0.195432 | -0.552023 |
| DOGE/USDT | 5 | -0.917831 | 0.976448 | -1.894279 |
| DOT/USDT | 14 | -4.558501 | 2.563153 | -7.121654 |
| ETH/USDT | 7 | -0.068486 | 1.273181 | -1.341667 |
| LINK/USDT | 9 | -1.627641 | 1.464963 | -3.092604 |
| LTC/USDT | 2 | -0.691255 | 0.196593 | -0.887849 |
| SOL/USDT | 4 | -0.483272 | 0.684273 | -1.167545 |
| XRP/USDT | 2 | -0.247282 | 0.394350 | -0.641632 |
| BNB/USDT | 0 | 0 | 0 | 0 |

The attribution table reports realized movement net of modeled spread/slippage in its
first PnL column, then subtracts fees. Its net column reconciles to the portfolio net
PnL within the persisted attribution precision (difference `1.4e-12 RUB`). All 11
traded symbols were net losers; ADA contributed 51 of 115 trades and
`-20.605263 RUB`, the largest symbol loss.

Logical compact PostgreSQL data attributable to this experiment is 1,044,224,805 bytes
(995.85 MiB, 2,014 bytes/decision): 464,207,077 decision-row bytes, 579,868,928 shared
payload-row bytes and 148,800 outcome-row bytes. This is below the 1,518.75 MiB
conservative hot preflight. The observed filesystem delta also includes PostgreSQL WAL
and checkpoints; free-space guard therefore remains authoritative during execution.

One deliberately hard-killed diagnostic run was preserved and later DISQUALIFIED. It
proved two fail-closed properties: progress ahead of a complete checkpoint no longer
moves backwards, and an account state that advanced beyond its last full financial
checkpoint is not silently rewound or presented as valid. Graceful checkpoint/resume
and retry idempotency pass; a process kill after Paper/Risk side effects but before the
next full checkpoint remains a documented limitation requiring a future cross-repository
event-sourced recovery design. Its losing/NO_ACTION audit was not deleted.

## Partitioning decision

Partitioning was not added. Measurement identified repeated JSON/TOAST as the immediate
cause, while the current table remains manageable and existing `(account_id,
decision_id)` identity would make a partition migration invasive. Content normalization,
archive and the redundant-index removal have measurable benefit without changing
identity. Reconsider time/experiment partitioning only when compact tables themselves
show index-maintenance or archival-scan pressure.

## Population storage benchmark

A fixed one-symbol, six-step synthetic experiment was executed with 1, 10 and 50
isolated PopulationMembers against the compact SQL repository. Decisions and private
outcomes scale per member; the six market payloads and one policy payload remain seven
physical shared payloads in every case:

| Members | Decisions | Context bytes | Shared payload bytes | Outcome bytes | Compressed payload total |
|---:|---:|---:|---:|---:|---:|
| 1 | 6 | 3,395 | 6,087 | 906 | 10,388 |
| 10 | 60 | 33,962 | 6,087 | 9,058 | 49,107 |
| 50 | 300 | 169,817 | 6,087 | 45,332 | 221,236 |

Without content addressing, the 6,087-byte common block would be copied 10/50 times.
The benchmark also proves that member-private decision, Risk and fill outcomes are not
collapsed together. Evolution was not implemented.

## Safety boundary

No Bybit/multi-exchange, private Binance API, key handling, real orders, withdrawal,
futures, leverage, shorts, LLM, agents or evolution code was added. No failed, losing,
WATCH or NO_ACTION history is automatically deleted. Phase 6.75 remains unstarted.

## Verification and readiness

Automated coverage includes compact semantic identity, exact Decimal output/outcome,
shared policy/market dedup, 1/10/50 populations, executable and NO_ACTION restart
reconstruction, losing-fill linkage, public history, correction chains, conflicting
outcomes, Risk-before-execution, deterministic archive bytes, checksum/corruption,
hot/cold equality, active-experiment rejection, storage-independent experiment result,
bounded buffers/disk reserve, progress high-water resume and forged checkpoints.

Final verification on 2026-08-11: `214 passed in 9.45s`; `compileall` completed without
errors; Alembic reports `20260810_0012 (head)`. The completed 30d experiment was read
from PostgreSQL for this report and was not rerun.

Phase 6.7A meets the compact storage, archive, public-history, 12×1d, safe 12×30d and
population requirements. The hard-kill gap described above is fail-closed rather than
silently recoverable. Recommendation before Phase 6.75: keep the current one-worker
defaults and immutable schema; design event-sourced per-step Paper/Risk recovery if
unattended crash continuation (rather than disqualification) becomes a product
requirement. Do not weaken account/checkpoint fingerprint checks.
