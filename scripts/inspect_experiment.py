from __future__ import annotations

import argparse
import asyncio
import json

from sqlalchemy import case, func, select

from monster.common.config import get_settings
from monster.experiment.metrics import aggregate_runs
from monster.storage.database import create_database_engine, create_session_factory
from monster.storage.experiment import SQLAlchemyExperimentRepository
from monster.storage.models import PaperPositionRow


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Inspect persisted Experiment Lab audit")
    parser.add_argument("--experiment-id", required=True)
    parser.add_argument(
        "--progress-only",
        action="store_true",
        help="Read compact run progress without loading run reports or integrity events",
    )
    parser.add_argument("--per-symbol-only", action="store_true")
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    engine = create_database_engine(get_settings().database_url)
    try:
        sessions = create_session_factory(engine)
        repository = SQLAlchemyExperimentRepository(sessions)
        record = await repository.get(args.experiment_id)
        if record is None:
            raise SystemExit("Experiment not found")
        progress = await repository.list_progress(args.experiment_id)
        if args.progress_only:
            print(
                json.dumps(
                    {
                        "experiment_id": args.experiment_id,
                        "status": record.status.value,
                        "progress": [item.model_dump(mode="json") for item in progress],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return
        runs = await repository.list_runs(args.experiment_id)
        members = await repository.list_members(args.experiment_id)
        events = await repository.list_integrity_events(args.experiment_id)
        per_symbol = {}
        async with sessions() as session:
            for run in runs:
                if run.replay_session_id is None:
                    continue
                rows = (
                    await session.execute(
                        select(
                            PaperPositionRow.symbol,
                            func.sum(
                                case((PaperPositionRow.status == "closed", 1), else_=0)
                            ).label("trade_count"),
                            func.sum(PaperPositionRow.realized_pnl).label("realized_pnl"),
                            func.sum(PaperPositionRow.fees_paid).label("fees"),
                        )
                        .where(PaperPositionRow.account_id == run.replay_session_id)
                        .group_by(PaperPositionRow.symbol)
                        .order_by(PaperPositionRow.symbol)
                    )
                ).all()
                per_symbol[run.run_id] = [
                    {
                        "symbol": row.symbol,
                        "trade_count": int(row.trade_count or 0),
                        "realized_pnl_rub": str(row.realized_pnl or 0),
                        "fees_rub": str(row.fees or 0),
                        "net_pnl_rub": str(
                            (row.realized_pnl or 0) - (row.fees or 0)
                        ),
                    }
                    for row in rows
                ]
        if args.per_symbol_only:
            print(json.dumps(per_symbol, ensure_ascii=False, indent=2))
            return
        reports = {
            member.monster_id: aggregate_runs(
                tuple(item for item in runs if item.monster_id == member.monster_id)
            ).model_dump(mode="json")
            for member in members
        }
        print(
            json.dumps(
                {
                    "experiment": record.model_dump(mode="json"),
                    "members": [item.model_dump(mode="json") for item in members],
                    "runs": [item.model_dump(mode="json") for item in runs],
                    "progress": [item.model_dump(mode="json") for item in progress],
                    "aggregate_reports": reports,
                    "integrity_events": [
                        item.model_dump(mode="json") for item in events
                    ],
                    "per_symbol": per_symbol,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
