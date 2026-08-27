from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from collections import Counter

from monster.common.config import get_settings
from monster.decision.metrics import control_baselines
from monster.replay.source import RepositoryHistoricalMarketDataSource
from monster.storage.candles import SQLAlchemyCandleRepository
from monster.storage.database import create_database_engine, create_session_factory
from monster.storage.decision import SQLAlchemyDecisionRepository
from monster.storage.paper import SQLAlchemyPaperRepository
from monster.storage.replay import SQLAlchemyReplaySessionStore


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Inspect persisted replay metadata/account")
    parser.add_argument("--session-id", required=True)
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    try:
        sessions = create_session_factory(engine)
        state = await SQLAlchemyReplaySessionStore(sessions).get(args.session_id)
        if state is None:
            raise SystemExit("Replay session not found")
        repository = SQLAlchemyPaperRepository(sessions, account_id=args.session_id)
        account = await repository.get_account()
        positions = await repository.list_positions()
        fills = await repository.list_fills()
        decisions = await SQLAlchemyDecisionRepository(sessions).list_decisions(
            args.session_id
        )
        dataset = await RepositoryHistoricalMarketDataSource(
            SQLAlchemyCandleRepository(sessions)
        ).load(state.config)
        controls = control_baselines(config=state.config, dataset=dataset)
        decision_counts = Counter(
            record.decision.action.value for record in decisions
        )
        decision_sequence = [
            {
                "decision_id": record.decision.decision_id,
                "action": record.decision.action.value,
                "reason_codes": record.decision.reason_codes,
            }
            for record in decisions
        ]
        sequence_fingerprint = hashlib.sha256(
            json.dumps(
                decision_sequence,
                ensure_ascii=True,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        print(
            json.dumps(
                {
                    "session": state.model_dump(mode="json"),
                    "dataset_integrity": dataset.integrity.model_dump(mode="json"),
                    "account": account.model_dump(mode="json"),
                    "positions": [item.model_dump(mode="json") for item in positions],
                    "fills": len(fills),
                    "execution_sources": sorted({fill.execution_data_source for fill in fills}),
                    "decisions": {
                        "total": len(decisions),
                        "by_action": dict(sorted(decision_counts.items())),
                        "risk_rejected": sum(
                            record.execution_status == "RISK_REJECTED"
                            for record in decisions
                        ),
                        "sequence_fingerprint": sequence_fingerprint,
                    },
                    "controls": [
                        control.model_dump(mode="json") for control in controls
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
