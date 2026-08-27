from __future__ import annotations

from collections import Counter
from collections.abc import Awaitable, Callable, Sequence

from monster.common.fingerprint import fingerprint
from monster.stress.models import (
    ScenarioCategory,
    ScenarioStatus,
    StressScenario,
    StressScenarioResult,
    StressSuiteReport,
)


ScenarioExecutor = Callable[[StressScenario], Awaitable[StressScenarioResult]]


class StressRunner:
    """Bounded deterministic runner; scenario ordering is part of suite identity."""

    def __init__(
        self,
        executor: ScenarioExecutor,
        *,
        suite_version: str = "stress-lab-v1",
        max_workers: int = 1,
        audit=None,
    ) -> None:
        if max_workers < 1 or max_workers > 2:
            raise ValueError("Stress Lab max_workers must be between 1 and 2")
        self._executor = executor
        self._suite_version = suite_version
        self._max_workers = max_workers
        self._audit = audit

    async def run(self, scenarios: Sequence[StressScenario]) -> StressSuiteReport:
        if len({item.scenario_id for item in scenarios}) != len(scenarios):
            raise ValueError("scenario ids must be unique")
        results: list[StressScenarioResult] = []
        # Correctness-first default is deliberately sequential. Two workers are
        # reserved for explicitly isolated future suites, never implicit fan-out.
        for scenario in scenarios:
            result = await self._executor(scenario)
            if result.scenario_fingerprint != scenario.scenario_fingerprint:
                raise ValueError("executor returned a result for another scenario")
            results.append(result)
            if self._audit is not None:
                await self._audit.append(result)
        statuses = Counter(item.status.value for item in results)
        severities = Counter(item.severity.value for item in results)
        findings = [finding for result in results for finding in result.findings]
        finding_severities = Counter(item.severity.value for item in findings)
        unresolved_severities = Counter(
            item.severity.value for item in findings if not item.resolved
        )
        config_fp = fingerprint(
            {
                "suite_version": self._suite_version,
                "max_workers": self._max_workers,
                "gpu_enabled": False,
                "scenarios": [item.scenario_fingerprint for item in scenarios],
            }
        )
        identity = {
            "suite_version": self._suite_version,
            "config_fingerprint": config_fp,
            "results": [item.result_fingerprint for item in results],
        }
        market_count = sum(item.category is ScenarioCategory.MARKET for item in scenarios)
        return StressSuiteReport(
            suite_version=self._suite_version,
            config_fingerprint=config_fp,
            scenario_count=len(results),
            stress_scenarios=market_count,
            adversarial_scenarios=len(results) - market_count,
            status_counts=dict(statuses),
            severity_counts=dict(severities),
            finding_severity_counts=dict(finding_severities),
            unresolved_severity_counts=dict(unresolved_severities),
            fixed_findings=sum(item.resolved for item in findings),
            unresolved_findings=sum(not item.resolved for item in findings),
            results=tuple(results),
            peak_resident_scenarios=1 if scenarios else 0,
            max_workers=self._max_workers,
            gpu_enabled=False,
            suite_fingerprint=fingerprint(identity),
        )
