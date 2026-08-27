from __future__ import annotations

import argparse
import asyncio
import json

from sqlalchemy import text

from monster.common.config import get_settings
from monster.storage.database import create_database_engine


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Read-only compact audit population storage analysis"
    )
    parser.add_argument("--experiment-id", required=True)
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    engine = create_database_engine(get_settings().database_url)
    try:
        async with engine.connect() as connection:
            row = (
                await connection.execute(
                    text(
                        """
                        WITH accounts AS (
                          SELECT account_id
                          FROM decision_audit_contexts
                          WHERE experiment_id = :experiment_id
                        ), decisions AS (
                          SELECT d.* FROM decision_audits d
                          JOIN accounts a USING (account_id)
                        ), refs AS (
                          SELECT policy_payload_fingerprint AS fingerprint FROM decisions
                          UNION
                          SELECT market_payload_fingerprint FROM decisions
                        ), payloads AS (
                          SELECT count(*) AS rows,
                                 coalesce(sum(pg_column_size(p)), 0) AS bytes,
                                 coalesce(sum(pg_column_size(payload_bytes)), 0)
                                   AS compressed_bytes
                          FROM decision_audit_payloads p
                          JOIN refs r ON r.fingerprint = p.payload_fingerprint
                        ), outcomes AS (
                          SELECT count(*) AS rows,
                                 coalesce(sum(pg_column_size(o)), 0) AS bytes
                          FROM decision_audit_outcomes o
                          JOIN accounts a USING (account_id)
                        )
                        SELECT
                          (SELECT count(*) FROM accounts) AS members,
                          count(*) AS decisions,
                          count(DISTINCT market_payload_fingerprint)
                            AS unique_market_payloads,
                          count(DISTINCT policy_payload_fingerprint)
                            AS unique_policy_payloads,
                          coalesce(sum(pg_column_size(decisions)), 0)
                            AS decision_row_bytes,
                          coalesce(sum(pg_column_size(context_payload)), 0)
                            AS decision_context_bytes,
                          payloads.rows AS shared_payload_rows,
                          payloads.bytes AS shared_payload_bytes,
                          payloads.compressed_bytes AS shared_compressed_bytes,
                          outcomes.rows AS outcome_rows,
                          outcomes.bytes AS outcome_bytes,
                          (
                            coalesce(sum(pg_column_size(decisions)), 0)
                            + payloads.bytes + outcomes.bytes
                          ) AS logical_total_bytes,
                          CASE WHEN count(*) = 0 THEN 0 ELSE (
                            coalesce(sum(pg_column_size(decisions)), 0)
                            + payloads.bytes + outcomes.bytes
                          ) / count(*) END AS logical_bytes_per_decision
                        FROM decisions, payloads, outcomes
                        GROUP BY payloads.rows, payloads.bytes,
                                 payloads.compressed_bytes,
                                 outcomes.rows, outcomes.bytes
                        """
                    ),
                    {"experiment_id": args.experiment_id},
                )
            ).mappings().one()
        print(json.dumps(dict(row), ensure_ascii=False, indent=2, default=str))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
