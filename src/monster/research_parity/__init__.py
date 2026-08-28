"""Offline, fail-closed financial parity contract for baseline-v1."""

from monster.research_parity.runner import build_baseline_parity_artifact
from monster.research_parity.verify import ParityMismatch, verify_golden

__all__ = ["ParityMismatch", "build_baseline_parity_artifact", "verify_golden"]
