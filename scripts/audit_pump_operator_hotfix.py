"""Read-only evidence for the Pump current-state and Operator CLI hotfix."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import text

from monster.common.config import get_settings
from monster.integrity.service import ForwardIntegrityService
from monster.market.models import Timeframe
from monster.pump.detector import PumpDetector
from monster.pump.service import load_current_pump_histories
from monster.runtime.reconciliation import ReconciliationEngine
from monster.runtime.repository import InMemoryRuntimeRepository
from monster.storage.candles import SQLAlchemyCandleRepository
from monster.storage.database import create_database_engine, create_session_factory
from monster.storage.forward import SQLAlchemyForwardRepository
from monster.storage.integrity import SQLAlchemyForwardIntegrityRepository
from monster.storage.paper import SQLAlchemyPaperRepository
from monster.storage.risk import SQLAlchemyRiskRepository


EXPERIMENT_ID = "865af814-d8c4-5024-8758-fc0c76d6b689"


async def run() -> dict[str, object]:
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    try:
        sessions = create_session_factory(engine)
        candles = SQLAlchemyCandleRepository(sessions)
        forward = SQLAlchemyForwardRepository(sessions)
        ledger = SQLAlchemyForwardIntegrityRepository(sessions)
        now = datetime.now(UTC)
        async with engine.connect() as connection:
            revision = str(await connection.scalar(text(
                "SELECT version_num FROM alembic_version"
            )))

        raw_latest = {}
        for symbol in settings.market_symbols:
            rows = await candles.get_latest(
                symbol, Timeframe.ONE_MINUTE, limit=61, source="binance"
            )
            raw_latest[symbol.value] = {
                "rows": len(rows),
                "closed_rows": sum(item.is_closed for item in rows),
                "open_rows": sum(not item.is_closed for item in rows),
                "latest_open_time": rows[-1].open_time if rows else None,
                "latest_close_time": rows[-1].close_time if rows else None,
                "latest_is_closed": rows[-1].is_closed if rows else None,
            }

        current_histories = await load_current_pump_histories(
            candles, settings.market_symbols, as_of=now
        )
        detector = PumpDetector(settings.market_symbols)
        current = detector.detect_historical(current_histories, as_of=now)
        historical_histories = {
            symbol: tuple(await candles.get_range(
                symbol,
                Timeframe.ONE_MINUTE,
                # Match the default /operator/pump-history six-hour window plus
                # its 61-minute point-in-time warmup.
                start_time=now - timedelta(hours=7, minutes=1),
                end_time=now + timedelta(minutes=1),
                source="binance",
            ))
            for symbol in settings.market_symbols
        }
        historical_same_as_of = detector.detect_historical(
            historical_histories, as_of=now
        )

        events = await ledger.list_events(EXPERIMENT_ID)
        selected_events = [
            item.model_dump(mode="json") for item in events
            if 45 <= item.sequence <= 50
        ]
        events_after_44 = [
            item.model_dump(mode="json") for item in events
            if item.sequence >= 45
        ]
        integrity = await ForwardIntegrityService(ledger).snapshot(
            EXPERIMENT_ID, now=now, record_checkpoint=False
        )
        results = await forward.list_results(EXPERIMENT_ID)
        result_identities = {
            (item.enrollment_id, item.trade_id) for item in results
        }
        ledger_identities = ForwardIntegrityService.authoritative_identities(events)
        experiment = await forward.latest_experiment(EXPERIMENT_ID)
        if experiment is None:
            raise RuntimeError("active forward experiment is missing")
        reconciliation = await ReconciliationEngine(
            InMemoryRuntimeRepository()
        ).reconcile(
            SQLAlchemyPaperRepository(sessions, account_id=settings.forward_account_id),
            SQLAlchemyRiskRepository(sessions),
            session_id="pump-operator-hotfix-read-only",
            apply=False,
        )
        return {
            "generated_at": now,
            "read_only": True,
            "db_revision": revision,
            "raw_latest_61": raw_latest,
            "closed_point_in_time_counts": {
                symbol.value: len(current_histories[symbol])
                for symbol in settings.market_symbols
            },
            "current_pump": current.model_dump(mode="json"),
            "history_same_as_of": historical_same_as_of.model_dump(mode="json"),
            "current_history_equal": current == historical_same_as_of,
            "pump_mode": "RESEARCH_SHADOW_ONLY",
            "opens_trades": False,
            "ledger_events_45_50": selected_events,
            "ledger_events_after_44": events_after_44,
            "ledger_events_45_50_count": len(selected_events),
            "ledger_events_45_50_completed_count": sum(
                item["event_type"] == "TRADE_COMPLETED" for item in selected_events
            ),
            "forward_integrity": integrity.model_dump(mode="json"),
            "result_rows": len(results),
            "result_ledger_match": result_identities == ledger_identities,
            "reconciliation": reconciliation.model_dump(mode="json"),
            "experiment": {
                "experiment_id": experiment.experiment_id,
                "state": experiment.state.value,
                "fingerprint": experiment.fingerprint,
                "baseline_fingerprint": experiment.frozen.baseline_fingerprint,
                "financial_config_fingerprint": experiment.config_fingerprint,
            },
            "production_started": False,
        }
    finally:
        await engine.dispose()


def main() -> int:
    payload = asyncio.run(run())
    output = Path("artifacts/pump_operator_hotfix/audit.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
