from __future__ import annotations

import argparse
import asyncio
import ctypes
import json
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text

from monster.autopsy.analyzer import TradeAutopsyAnalyzer
from monster.autopsy.models import AnalysisMode
from monster.autopsy.protocol import CausalProtocolConfig
from monster.autopsy.service import TradeAutopsyService
from monster.common.config import get_settings
from monster.intelligence.registry import default_source_registry
from monster.intelligence.service import IntelligenceService
from monster.storage.autopsy import SQLAlchemyAutopsyRepository
from monster.storage.autopsy_source import SavedTradeAutopsyLoader
from monster.storage.database import create_database_engine, create_session_factory
from monster.storage.intelligence import SQLAlchemyIntelligenceRepository


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run bounded deterministic autopsy over saved closed trades")
    parser.add_argument("--account-id", required=True)
    parser.add_argument("--trade-id")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--mode", choices=[item.value for item in AnalysisMode], default=AnalysisMode.MARKET_ONLY.value)
    parser.add_argument("--resume", action="store_true", help="Idempotently continue; completed identities are reused")
    parser.add_argument("--output", default="artifacts/phase8_5_autopsy_pilot.json")
    return parser.parse_args()


async def relation_bytes(sessions) -> int:
    async with sessions() as session:
        return int((await session.scalar(text("""
            SELECT COALESCE(sum(pg_total_relation_size(c.oid)), 0)
            FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname=current_schema() AND c.relkind='r'
              AND c.relname IN ('trade_autopsies','experience_records','autopsy_audit_events')
        """))) or 0)


def representative(values, limit):
    ordered = sorted(values, key=lambda item: (item.symbol.value, item.opened_at, item.position_id))
    winners = [item for item in ordered if item.realized_pnl - item.fees_paid > 0]
    losers = [item for item in ordered if item.realized_pnl - item.fees_paid <= 0]
    selected = []
    seen_symbols = set()
    pools = [sorted(winners, key=lambda value: (value.symbol.value, value.closed_at - value.opened_at)),
             sorted(losers, key=lambda value: (value.symbol.value, value.closed_at - value.opened_at))]
    while len(selected) < limit and any(pools):
        for pool in pools:
            if not pool:
                continue
            preferred = next((item for item in pool if item.symbol not in seen_symbols), pool[0])
            pool.remove(preferred)
            selected.append(preferred)
            seen_symbols.add(preferred.symbol)
            if len(selected) >= limit:
                return selected
    for item in sorted(ordered, key=lambda value: (value.closed_at - value.opened_at, value.position_id)):
        if item not in selected:
            selected.append(item)
        if len(selected) >= limit:
            break
    return selected


def peak_rss_bytes() -> int:
    """Windows peak working set without adding a monitoring dependency."""
    class ProcessMemoryCounters(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
        ]
    counters = ProcessMemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(ProcessMemoryCounters), ctypes.c_ulong]
    psapi.GetProcessMemoryInfo.restype = ctypes.c_int
    handle = kernel32.GetCurrentProcess()
    if not psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
        return 0
    return int(counters.PeakWorkingSetSize)


async def main() -> None:
    args = parse_args()
    settings = get_settings()
    config = CausalProtocolConfig(max_workers=settings.autopsy_max_workers, max_trades_per_run=settings.autopsy_max_trades_per_run)
    if not 1 <= args.limit <= config.max_trades_per_run:
        raise SystemExit(f"--limit must be between 1 and {config.max_trades_per_run}")
    engine = create_database_engine(settings.database_url)
    sessions = create_session_factory(engine)
    intelligence = None
    if args.mode != AnalysisMode.MARKET_ONLY.value:
        intelligence = IntelligenceService(SQLAlchemyIntelligenceRepository(sessions), default_source_registry())
        await intelligence.initialize()
    loader = SavedTradeAutopsyLoader(sessions, account_id=args.account_id, intelligence=intelligence, config=config)
    repository = SQLAlchemyAutopsyRepository(sessions)
    service = TradeAutopsyService(repository, TradeAutopsyAnalyzer(config))
    peak_rss = peak_rss_bytes()
    started = time.perf_counter()
    analysis_started_at = datetime.now(UTC)
    before = await relation_bytes(sessions)
    try:
        positions = await loader.list_closed_positions(limit=config.max_trades_per_run, trade_id=args.trade_id)
        if not positions:
            raise SystemExit("No completed saved trades found")
        selected = positions[:1] if args.trade_id else representative(positions, args.limit)
        outputs = []
        total_evidence_load_seconds = 0.0
        total_analysis_write_seconds = 0.0
        for position in selected:
            item_started = time.perf_counter()
            load_started = time.perf_counter()
            input_value = await loader.load(position, mode=AnalysisMode(args.mode), analysis_started_at=analysis_started_at)
            evidence_load_seconds = time.perf_counter() - load_started
            analysis_write_started = time.perf_counter()
            autopsy, experience, _, inserted = await service.analyze(input_value)
            analysis_write_seconds = time.perf_counter() - analysis_write_started
            total_evidence_load_seconds += evidence_load_seconds
            total_analysis_write_seconds += analysis_write_seconds
            peak_rss = max(peak_rss, peak_rss_bytes())
            outputs.append({
                "autopsy_id": autopsy.autopsy_id,
                "trade_id": autopsy.trade_id,
                "symbol": autopsy.symbol.value,
                "net_pnl_rub": str(autopsy.execution_costs.net_pnl_rub),
                "win": autopsy.execution_costs.net_pnl_rub > 0,
                "duration_seconds": (autopsy.exit_time - autopsy.entry_time).total_seconds(),
                "primary_attribution": autopsy.primary_attribution.value,
                "process_quality": autopsy.process_quality.value,
                "labels": [item.value for item in experience.labels],
                "quality": autopsy.quality.overall_evidence_quality.value,
                "inserted": inserted,
                "evidence_load_seconds": evidence_load_seconds,
                "analysis_and_write_seconds": analysis_write_seconds,
                "runtime_seconds": time.perf_counter() - item_started,
            })
        after = await relation_bytes(sessions)
        aggregate_started = time.perf_counter()
        summary = await service.summary()
        aggregate_query_seconds = time.perf_counter() - aggregate_started
        runtime = time.perf_counter() - started
        payload = {
            "completed_at": datetime.now(UTC).isoformat(),
            "account_id": args.account_id,
            "mode": args.mode,
            "protocol_version": config.version,
            "protocol_fingerprint": config.fingerprint,
            "trades": len(outputs),
            "wins": sum(item["win"] for item in outputs),
            "losses": sum(not item["win"] for item in outputs),
            "symbols": sorted({item["symbol"] for item in outputs}),
            "attribution_counts": dict(sorted(Counter(item["primary_attribution"] for item in outputs).items())),
            "process_quality_counts": dict(sorted(Counter(item["process_quality"] for item in outputs).items())),
            "pilot_unknown": sum(item["primary_attribution"] in {"UNKNOWN", "MULTIFACTOR_UNRESOLVED"} for item in outputs),
            "aggregate_memory": summary.model_dump(mode="json"),
            "runtime_seconds": runtime,
            "runtime_per_trade_seconds": runtime / len(outputs),
            "evidence_load_seconds": total_evidence_load_seconds,
            "evidence_load_per_trade_seconds": total_evidence_load_seconds / len(outputs),
            "analysis_and_write_seconds": total_analysis_write_seconds,
            "analysis_and_write_per_trade_seconds": total_analysis_write_seconds / len(outputs),
            "aggregate_query_seconds": aggregate_query_seconds,
            "peak_rss_bytes": peak_rss,
            "storage_before_bytes": before,
            "storage_after_bytes": after,
            "storage_growth_bytes": after - before,
            "results": outputs,
            "new_trading_replay": False,
        }
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
