from __future__ import annotations

import argparse
import asyncio
import json

from sqlalchemy import text

from monster.common.config import get_settings
from monster.storage.database import create_database_engine


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Read-only decision audit storage analysis")
    parser.add_argument("--account-id", required=True)
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    engine = create_database_engine(get_settings().database_url)
    try:
        async with engine.connect() as connection:
            aggregate = (
                await connection.execute(
                    text(
                        """
                        SELECT
                          count(*) AS rows,
                          sum(pg_column_size(d)) AS row_bytes,
                          avg(pg_column_size(d)) AS avg_row_bytes,
                          sum(pg_column_size(decision_payload)) AS payload_bytes,
                          avg(pg_column_size(decision_payload)) AS avg_payload_bytes,
                          sum(pg_column_size(reason_codes)) AS reason_bytes,
                          count(*) FILTER (
                            WHERE audit_schema_version = 'compact-v1'
                          ) AS compact_rows,
                          coalesce(sum(pg_column_size(context_payload)), 0)
                            AS compact_context_bytes,
                          count(DISTINCT md5((decision_payload -> 'policy_snapshot')::text))
                            AS unique_policy_payloads,
                          count(DISTINCT input_fingerprint) AS unique_inputs
                        FROM decision_audits d
                        WHERE account_id = :account_id
                        """
                    ),
                    {"account_id": args.account_id},
                )
            ).mappings().one()
            fields = (
                await connection.execute(
                    text(
                        """
                        SELECT field, sum(bytes) AS bytes, avg(bytes) AS avg_bytes,
                               max(bytes) AS max_bytes
                        FROM (
                          SELECT key AS field, pg_column_size(value) AS bytes
                          FROM decision_audits d,
                          LATERAL json_each(
                            CASE WHEN json_typeof(d.decision_payload) = 'object'
                              THEN d.decision_payload ELSE '{}'::json END
                          ) e(key, value)
                          WHERE d.account_id = :account_id
                            AND json_typeof(d.decision_payload) = 'object'
                        ) values_by_field
                        GROUP BY field
                        ORDER BY bytes DESC
                        """
                    ),
                    {"account_id": args.account_id},
                )
            ).mappings().all()
            inputs = (
                await connection.execute(
                    text(
                        """
                        SELECT field, sum(bytes) AS bytes, avg(bytes) AS avg_bytes,
                               max(bytes) AS max_bytes
                        FROM (
                          SELECT key AS field, pg_column_size(value) AS bytes
                          FROM decision_audits d,
                          LATERAL json_each(
                            CASE WHEN json_typeof(d.decision_payload) = 'object'
                              THEN d.decision_payload -> 'input_snapshot'
                              ELSE '{}'::json END
                          ) e(key, value)
                          WHERE d.account_id = :account_id
                            AND json_typeof(d.decision_payload) = 'object'
                        ) values_by_field
                        GROUP BY field
                        ORDER BY bytes DESC
                        """
                    ),
                    {"account_id": args.account_id},
                )
            ).mappings().all()
            compact = (
                await connection.execute(
                    text(
                        """
                        WITH referenced AS (
                          SELECT policy_payload_fingerprint AS fingerprint
                          FROM decision_audits WHERE account_id = :account_id
                          UNION
                          SELECT market_payload_fingerprint
                          FROM decision_audits WHERE account_id = :account_id
                        ), payload AS (
                          SELECT count(*) AS rows,
                                 coalesce(sum(pg_column_size(p)), 0) AS row_bytes,
                                 coalesce(sum(pg_column_size(payload_bytes)), 0)
                                   AS compressed_payload_bytes,
                                 coalesce(sum(uncompressed_bytes), 0)
                                   AS uncompressed_payload_bytes
                          FROM decision_audit_payloads p
                          JOIN referenced r ON r.fingerprint = p.payload_fingerprint
                        ), outcomes AS (
                          SELECT count(*) AS rows,
                                 coalesce(sum(pg_column_size(o)), 0) AS row_bytes,
                                 coalesce(sum(pg_column_size(outcome_payload)), 0)
                                   AS compressed_payload_bytes
                          FROM decision_audit_outcomes o
                          WHERE account_id = :account_id
                        )
                        SELECT payload.rows AS shared_payload_rows,
                               payload.row_bytes AS shared_payload_row_bytes,
                               payload.compressed_payload_bytes
                                 AS shared_compressed_payload_bytes,
                               payload.uncompressed_payload_bytes
                                 AS shared_uncompressed_payload_bytes,
                               outcomes.rows AS outcome_rows,
                               outcomes.row_bytes AS outcome_row_bytes,
                               outcomes.compressed_payload_bytes
                                 AS outcome_compressed_payload_bytes
                        FROM payload, outcomes
                        """
                    ),
                    {"account_id": args.account_id},
                )
            ).mappings().one()
            relations = {}
            for table_name in (
                "decision_audits",
                "decision_audit_payloads",
                "decision_audit_contexts",
                "decision_audit_outcomes",
                "decision_audit_corrections",
                "decision_theses",
                "risk_decisions",
                "paper_transactions",
            ):
                row = (
                    await connection.execute(
                        text(
                            """
                            SELECT pg_relation_size(:name) AS table_bytes,
                                   pg_indexes_size(:name) AS index_bytes,
                                   pg_total_relation_size(:name) AS total_bytes
                            """
                        ),
                        {"name": table_name},
                    )
                ).mappings().one()
                relations[table_name] = dict(row)
        payload = {
            "account_id": args.account_id,
            "aggregate": dict(aggregate),
            "decision_payload_fields": [dict(row) for row in fields],
            "input_snapshot_fields": [dict(row) for row in inputs],
            "compact": dict(compact),
            "relations": relations,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
