from __future__ import annotations

import asyncio
import ctypes
import json
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

from monster.agents.evidence import AgentEvidenceBuilder, make_evidence_item
from monster.agents.models import EvidenceKind, KnowledgeMode, ResearchMode
from monster.agents.provider import DeterministicAgentModelProvider
from monster.agents.repository import InMemoryAgentResearchRepository
from monster.agents.sandbox import AgentSandbox


def peak_rss_bytes() -> int:
    class Counters(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong)] + [(name, ctypes.c_size_t) for name in (
            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
            "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage",
        )]
    counters = Counters(); counters.cb = ctypes.sizeof(counters)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True); psapi = ctypes.WinDLL("psapi", use_last_error=True)
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(Counters), ctypes.c_ulong]
    return int(counters.PeakWorkingSetSize) if psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb) else 0


async def main() -> None:
    source = json.loads(Path("artifacts/phase8_5_autopsy_pilot_final.json").read_text(encoding="utf-8"))
    selected = source["results"][:10]
    repository = InMemoryAgentResearchRepository()
    provider = DeterministicAgentModelProvider()
    sandbox = AgentSandbox(provider, repository)
    builder = AgentEvidenceBuilder()
    started = time.perf_counter(); peak = peak_rss_bytes(); results = []
    base = datetime.fromisoformat(source["completed_at"]).astimezone(UTC)
    for index, saved in enumerate(selected):
        at = base + timedelta(seconds=index)
        attrs = {
            "autopsy_id": saved["autopsy_id"], "primary_attribution": saved["primary_attribution"],
            "process_quality": saved["process_quality"], "labels": saved["labels"],
            "stance": "BEAR" if saved["process_quality"] == "BAD" else "UNKNOWN",
        }
        items = (
            make_evidence_item(EvidenceKind.THESIS, f"artifact:{saved['trade_id']}:thesis", known_at=at, occurred_at=at, summary="Saved compact trade-autopsy identity and process evidence.", attributes=attrs, priority=100),
            make_evidence_item(EvidenceKind.AUTOPSY_HYPOTHESIS, f"artifact:{saved['autopsy_id']}:hypothesis", known_at=at, occurred_at=at, summary="Saved deterministic attribution, not causal proof.", attributes=attrs, priority=80),
            make_evidence_item(EvidenceKind.COVERAGE, f"artifact:{saved['trade_id']}:coverage", known_at=at, occurred_at=at, summary="Historical external coverage unavailable; MARKET_ONLY evidence.", attributes={"quality": saved["quality"]}, priority=60),
        )
        bundle = builder.build(subject_type="SAVED_AUTOPSY_ARTIFACT", subject_id=saved["trade_id"], subject=f"Saved bounded autopsy evidence for {saved['symbol']}", symbol=saved["symbol"], analysis_time=at, analysis_mode=ResearchMode.RETROSPECTIVE_AUTOPSY, knowledge_mode=KnowledgeMode.MARKET_ONLY, items=items, coverage_limitations=("artifact_contains_compact_autopsy_projection_only", "external_evidence_disabled"))
        results.append(await sandbox.run(bundle)); peak = max(peak, peak_rss_bytes())
    runtime = time.perf_counter() - started
    sizes = [item.run.bundle_serialized_bytes + sum(len(op.model_dump_json()) for op in item.opinions) + len(item.conclusion.model_dump_json()) for item in results]
    payload = {
        "completed_at": datetime.now(UTC).isoformat(), "source_artifact": "artifacts/phase8_5_autopsy_pilot_final.json",
        "pilot_type": "BOUNDED_SAVED_AUTOPSY_ARTIFACT", "database_persistence": False,
        "runs": len(results), "provider": provider.provider_name, "real_llm": False,
        "runtime_seconds": runtime, "latency_per_run_seconds": runtime / len(results), "peak_rss_bytes": peak,
        "average_bundle_bytes": sum(item.run.bundle_serialized_bytes for item in results) / len(results),
        "average_compact_storage_bytes_per_run": sum(sizes) / len(sizes),
        "projected_storage_bytes": {str(n): round(sum(sizes) / len(sizes) * n) for n in (100, 1000, 10000)},
        "bull_bear_disagreement": sum(item.conclusion.overall_state.value == "CONFLICTED" for item in results),
        "abstentions": sum(op.status.value == "ABSTAIN" for item in results for op in item.opinions),
        "unsupported_claims": sum(op.unsupported_claim_count for item in results for op in item.opinions),
        "skeptic_flags": sum(len(item.conclusion.skeptic_flags) for item in results),
        "coordinator_states": dict(Counter(item.conclusion.overall_state.value for item in results)),
        "requests": sum(item.run.usage.requests for item in results),
        "input_tokens": sum(item.run.usage.input_tokens for item in results),
        "output_tokens": sum(item.run.usage.output_tokens for item in results),
        "estimated_cost": None, "financial_evaluation": False, "new_trading_replay": False,
    }
    Path("artifacts/phase9_0a_artifact_pilot.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())

