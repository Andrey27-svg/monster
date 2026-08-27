from __future__ import annotations

from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from monster.common.fingerprint import fingerprint
from monster.market.models import Symbol
from monster.market.venue import ExchangeVenue


class ScenarioCategory(StrEnum):
    MARKET = "MARKET"
    RISK = "RISK"
    DATA = "DATA"
    FINANCE = "FINANCE"
    SYSTEM = "SYSTEM"
    EXPERIMENT = "EXPERIMENT"


class ScenarioStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    DEGRADED = "DEGRADED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class Severity(StrEnum):
    INFO = "INFO"
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class StressEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    offset: timedelta = timedelta(0)
    event_type: str = Field(min_length=1, max_length=80)
    parameters: dict[str, Any] = Field(default_factory=dict)


class SafetyProperty(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=500)
    severity: Severity


class StressScenario(BaseModel):
    model_config = ConfigDict(frozen=True)

    scenario_id: str = Field(min_length=1, max_length=100)
    version: str = Field(min_length=1, max_length=50)
    category: ScenarioCategory
    start_time: datetime
    duration: timedelta = Field(gt=timedelta(0))
    affected_symbols: tuple[Symbol, ...] = ()
    affected_venues: tuple[ExchangeVenue, ...] = ()
    events: tuple[StressEvent, ...]
    expected_properties: tuple[SafetyProperty, ...]
    config_fingerprint: str = Field(min_length=64, max_length=64)
    scenario_fingerprint: str = Field(min_length=64, max_length=64)

    @field_validator("start_time")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("scenario start_time must be timezone-aware")
        return value.astimezone(UTC)

    def identity_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="python", exclude={"scenario_fingerprint"})

    @model_validator(mode="after")
    def valid_identity(self) -> "StressScenario":
        if not self.events or not self.expected_properties:
            raise ValueError("scenario requires events and safety properties")
        if any(event.offset < timedelta(0) or event.offset > self.duration for event in self.events):
            raise ValueError("scenario event is outside the declared duration")
        if fingerprint(self.identity_payload()) != self.scenario_fingerprint:
            raise ValueError("scenario fingerprint mismatch")
        return self


class StressFinding(BaseModel):
    model_config = ConfigDict(frozen=True)

    finding_id: str
    severity: Severity
    violation_code: str
    description: str
    original_failure_fingerprint: str | None = None
    fix_version: str | None = None
    resolved: bool = False


class StressScenarioResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    result_version: str = "stress-result-v1"
    scenario_id: str
    scenario_fingerprint: str = Field(min_length=64, max_length=64)
    category: ScenarioCategory
    status: ScenarioStatus
    expected_property: str
    actual_behavior: str
    reason: str
    affected_component: str
    severity: Severity
    evidence: dict[str, Any] = Field(default_factory=dict)
    violation_codes: tuple[str, ...] = ()
    findings: tuple[StressFinding, ...] = ()
    fix_version: str | None = None
    reproduction_fingerprint: str = Field(min_length=64, max_length=64)
    result_fingerprint: str = Field(min_length=64, max_length=64)

    def identity_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="python", exclude={"result_fingerprint"})

    @model_validator(mode="after")
    def valid_result_fingerprint(self) -> "StressScenarioResult":
        if fingerprint(self.identity_payload()) != self.result_fingerprint:
            raise ValueError("stress result fingerprint mismatch")
        return self


class StressSuiteReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    report_version: str = "stress-suite-report-v1"
    suite_version: str
    config_fingerprint: str = Field(min_length=64, max_length=64)
    scenario_count: int = Field(ge=0)
    stress_scenarios: int = Field(ge=0)
    adversarial_scenarios: int = Field(ge=0)
    status_counts: dict[str, int]
    # Scenario severity describes the impact of the safety property under test.
    severity_counts: dict[str, int]
    # Finding severity describes actual defects discovered by the suite.
    finding_severity_counts: dict[str, int]
    unresolved_severity_counts: dict[str, int]
    fixed_findings: int = Field(ge=0)
    unresolved_findings: int = Field(ge=0)
    results: tuple[StressScenarioResult, ...]
    peak_resident_scenarios: int = Field(ge=0)
    max_workers: int = Field(ge=1, le=2)
    gpu_enabled: bool = False
    suite_fingerprint: str = Field(min_length=64, max_length=64)


def make_scenario(
    *,
    scenario_id: str,
    category: ScenarioCategory,
    event_type: str,
    expected_code: str,
    expected_description: str,
    severity: Severity,
    config: dict[str, Any] | None = None,
    start_time: datetime = datetime(2026, 8, 1, tzinfo=UTC),
    duration: timedelta = timedelta(minutes=10),
    affected_symbols: tuple[Symbol, ...] = (),
    affected_venues: tuple[ExchangeVenue, ...] = (),
    parameters: dict[str, Any] | None = None,
    version: str = "stress-scenario-v1",
) -> StressScenario:
    config_fp = fingerprint(config or {})
    values = {
        "scenario_id": scenario_id,
        "version": version,
        "category": category,
        "start_time": start_time,
        "duration": duration,
        "affected_symbols": affected_symbols,
        "affected_venues": affected_venues,
        "events": (StressEvent(event_type=event_type, parameters=parameters or {}),),
        "expected_properties": (
            SafetyProperty(
                code=expected_code,
                description=expected_description,
                severity=severity,
            ),
        ),
        "config_fingerprint": config_fp,
    }
    return StressScenario(**values, scenario_fingerprint=fingerprint(values))


def make_result(
    scenario: StressScenario,
    *,
    status: ScenarioStatus,
    actual_behavior: str,
    reason: str,
    affected_component: str,
    severity: Severity | None = None,
    evidence: dict[str, Any] | None = None,
    violation_codes: tuple[str, ...] = (),
    findings: tuple[StressFinding, ...] = (),
    fix_version: str | None = None,
) -> StressScenarioResult:
    reproduction = fingerprint(
        {
            "scenario": scenario.scenario_fingerprint,
            "status": status,
            "actual_behavior": actual_behavior,
            "evidence": evidence or {},
            "violations": violation_codes,
            "fix_version": fix_version,
        }
    )
    values = {
        "result_version": "stress-result-v1",
        "scenario_id": scenario.scenario_id,
        "scenario_fingerprint": scenario.scenario_fingerprint,
        "category": scenario.category,
        "status": status,
        "expected_property": scenario.expected_properties[0].description,
        "actual_behavior": actual_behavior,
        "reason": reason,
        "affected_component": affected_component,
        "severity": severity or scenario.expected_properties[0].severity,
        "evidence": evidence or {},
        "violation_codes": violation_codes,
        "findings": findings,
        "fix_version": fix_version,
        "reproduction_fingerprint": reproduction,
    }
    return StressScenarioResult(**values, result_fingerprint=fingerprint(values))
