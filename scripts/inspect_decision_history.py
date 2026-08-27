from __future__ import annotations

import argparse
import asyncio
import json

from monster.common.config import get_settings
from monster.storage.database import create_database_engine, create_session_factory
from monster.storage.decision import SQLAlchemyDecisionRepository


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Read the public Monster decision-history projection"
    )
    parser.add_argument("--account-id", required=True)
    parser.add_argument("--limit", type=int, default=100)
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    if args.limit < 1 or args.limit > 10_000:
        raise SystemExit("--limit must be between 1 and 10000")
    engine = create_database_engine(get_settings().database_url)
    try:
        repository = SQLAlchemyDecisionRepository(create_session_factory(engine))
        values = []
        async for item in repository.iter_history(
            args.account_id, batch_size=min(args.limit, 1000)
        ):
            values.append(item.model_dump(mode="json"))
            if len(values) >= args.limit:
                break
        print(json.dumps(values, ensure_ascii=False, indent=2))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
