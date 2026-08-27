"""Phase 9.4 research-only strategy hypotheses.

This package is intentionally downstream of immutable Phase 9.2/9.3 evidence
and has no imports from live Scanner, Decision, Paper, or execution runtimes.
"""

from monster.strategy_research_v2.configs import preregistered_v2_strategies
from monster.strategy_research_v2.models import (
    CandidateGate,
    HistoricalOverlapAudit,
    StrategyEvidence,
    StrategyResearchV2Manifest,
)

__all__ = [
    "CandidateGate",
    "HistoricalOverlapAudit",
    "StrategyEvidence",
    "StrategyResearchV2Manifest",
    "preregistered_v2_strategies",
]
