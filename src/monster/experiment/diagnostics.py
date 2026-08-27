from __future__ import annotations

from monster.decision.models import DecisionAuditRecord
from monster.decision.policy import DecisionPolicyConfig
from monster.experiment.models import GateDiagnostics
from monster.experiment.streaming import StreamingGateAccumulator


def calculate_gate_diagnostics(
    records: list[DecisionAuditRecord], config: DecisionPolicyConfig
) -> GateDiagnostics:
    """Legacy materialized adapter retained for equivalence/regression tests."""
    accumulator = StreamingGateAccumulator(config)
    for record in records:
        accumulator.observe(record)
    return accumulator.result()
