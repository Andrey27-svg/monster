from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from monster.decision.models import ControlBaseline, DecisionCounts
from monster.experiment.fingerprint import deterministic_id, fingerprint
from monster.market.models import Symbol
from monster.replay.models import ExecutionAssumptions, ReplaySourceCursor


class DatasetRole(StrEnum):
    TRAIN = "TRAIN"
    VALIDATION = "VALIDATION"
    TEST = "TEST"
    HOLDOUT = "HOLDOUT"


class ExperimentStatus(StrEnum):
    CREATED = "CREATED"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    DISQUALIFIED = "DISQUALIFIED"


class RunStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    DISQUALIFIED = "DISQUALIFIED"


class RunProgressState(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class IntegritySeverity(StrEnum):
    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


class IntegrityViolationType(StrEnum):
    PARTITION_ACCESS = "partition_access"
    PARTITION_LEAKAGE = "partition_leakage"
    FUTURE_DATA = "future_data_violation"
    CONFIG_MUTATION = "config_mutation"
    DUPLICATE_INTENT = "duplicate_intent_attempt"
    REPEATED_THESIS_ABUSE = "repeated_thesis_abuse"
    ORDER_SPLITTING = "order_splitting_attempt"
    EXECUTION_RISK_MISMATCH = "execution_risk_mismatch"
    AUDIT_MISMATCH = "audit_mismatch"
    CHECKPOINT_TAMPERING = "checkpoint_tampering"
    DATASET_MUTATION = "dataset_mutation"


class IntegrityDisposition(StrEnum):
    VALID = "VALID"
    WARNING = "WARNING"
    DISQUALIFIED = "DISQUALIFIED"


class LifeState(StrEnum):
    HEALTHY = "HEALTHY"
    CAUTION = "CAUTION"
    DEFENSIVE = "DEFENSIVE"
    SURVIVAL = "SURVIVAL"
    CRITICAL = "CRITICAL"
    DEAD = "DEAD"


class ResourcePolicy(BaseModel):
    model_config = ConfigDict(frozen=True)

    max_workers: int = Field(default=1, ge=1, le=2)
    batch_size: int = Field(default=10, ge=1, le=100)
    max_rss_mb: int = Field(default=2048, ge=128)
    rss_soft_limit_mb: int = Field(default=1536, ge=64)
    max_average_cpu_percent: float = Field(default=75.0, gt=0, le=100)
    cpu_soft_limit_percent: float = Field(default=60.0, gt=0, le=100)
    disk_output_limit_mb: int = Field(default=2048, ge=16)
    cold_archive_limit_mb: int = Field(default=512, ge=16)
    minimum_free_disk_reserve_mb: int = Field(default=10240, ge=512)
    audit_write_buffer_rows: int = Field(default=100, ge=1, le=1000)
    cache_max_entries: int = Field(default=4096, ge=1, le=100000)
    checkpoint_interval_steps: int = Field(default=300, ge=1, le=100000)
    progress_interval_steps: int = Field(default=60, ge=1, le=100000)
    adaptive_pause_seconds: float = Field(default=0.05, ge=0, le=5)
    checkpoint_after_each_run: bool = True
    compact_logging: bool = True
    gpu_enabled: bool = False

    @field_validator("gpu_enabled")
    @classmethod
    def phase_has_no_gpu(cls, value: bool) -> bool:
        if value:
            raise ValueError("GPU usage is disabled in the Experiment Lab")
        return value

    @model_validator(mode="after")
    def ordered_resource_thresholds(self) -> "ResourcePolicy":
        if self.rss_soft_limit_mb >= self.max_rss_mb:
            raise ValueError("RSS soft limit must be below hard limit")
        if self.cpu_soft_limit_percent >= self.max_average_cpu_percent:
            raise ValueError("CPU soft limit must be below hard limit")
        return self


class ExperimentPeriod(BaseModel):
    model_config = ConfigDict(frozen=True)

    period_id: str = Field(min_length=1, max_length=100)
    start_time: datetime
    end_time: datetime
    evaluation_role: DatasetRole
    dataset_fingerprint: str = Field(min_length=64, max_length=64)

    @field_validator("start_time", "end_time")
    @classmethod
    def normalized_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("experiment timestamps must be timezone-aware")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def valid_period(self) -> "ExperimentPeriod":
        if self.start_time >= self.end_time:
            raise ValueError("period start_time must be before end_time")
        if any(
            value.second != 0 or value.microsecond != 0
            for value in (self.start_time, self.end_time)
        ):
            raise ValueError("experiment period must align to whole minutes")
        return self


class ExperimentSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    experiment_id: str = Field(min_length=1, max_length=100)
    experiment_version: str = "experiment-v1"
    name: str = Field(min_length=1, max_length=200)
    created_at: datetime
    strategy_id: str = "deterministic-baseline"
    strategy_version: str
    strategy_config: dict[str, Any]
    strategy_config_fingerprint: str = Field(min_length=64, max_length=64)
    risk_config: dict[str, Any]
    risk_config_fingerprint: str = Field(min_length=64, max_length=64)
    symbols: tuple[Symbol, ...]
    periods: tuple[ExperimentPeriod, ...]
    warmup_candles: int = Field(default=500, ge=61, le=5000)
    starting_capital_rub: Decimal = Field(gt=0)
    execution: ExecutionAssumptions
    rub_per_usdt: Decimal = Field(gt=0)
    dataset_fingerprint: str = Field(min_length=64, max_length=64)
    resource_policy: ResourcePolicy = ResourcePolicy()
    code_build_fingerprint: str = Field(min_length=1, max_length=100)
    seed: int = 0

    @field_validator("created_at")
    @classmethod
    def normalized_created_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("created_at must be timezone-aware")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def immutable_contract(self) -> "ExperimentSpec":
        if not self.symbols or len(set(self.symbols)) != len(self.symbols):
            raise ValueError("experiment symbols must be non-empty and unique")
        if not self.periods or len({period.period_id for period in self.periods}) != len(
            self.periods
        ):
            raise ValueError("experiment periods must be non-empty and uniquely named")
        ordered = sorted(self.periods, key=lambda item: item.start_time)
        for previous, current in zip(ordered, ordered[1:]):
            if current.start_time < previous.end_time:
                raise ValueError("experiment periods must not overlap")
        if fingerprint(self.strategy_config) != self.strategy_config_fingerprint:
            raise ValueError("strategy config fingerprint mismatch")
        if fingerprint(self.risk_config) != self.risk_config_fingerprint:
            raise ValueError("risk config fingerprint mismatch")
        aggregate_dataset = fingerprint(
            [
                {
                    "period_id": item.period_id,
                    "dataset_fingerprint": item.dataset_fingerprint,
                }
                for item in self.periods
            ]
        )
        if aggregate_dataset != self.dataset_fingerprint:
            raise ValueError("aggregate dataset fingerprint mismatch")
        expected_id = deterministic_id("experiment", self.identity_payload())
        legacy_expected_id = deterministic_id(
            "experiment", self._phase_6_5_identity_payload()
        )
        phase_6_6_expected_id = deterministic_id(
            "experiment", self._phase_6_6_identity_payload()
        )
        if self.experiment_id not in {
            expected_id,
            legacy_expected_id,
            phase_6_6_expected_id,
        }:
            raise ValueError("experiment_id does not match immutable spec")
        return self

    def identity_payload(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "created_at": self.created_at,
            "experiment_version": self.experiment_version,
            "strategy_id": self.strategy_id,
            "strategy_version": self.strategy_version,
            "strategy_config_fingerprint": self.strategy_config_fingerprint,
            "risk_config_fingerprint": self.risk_config_fingerprint,
            "symbols": self.symbols,
            "periods": self.periods,
            "warmup_candles": self.warmup_candles,
            "starting_capital_rub": self.starting_capital_rub,
            "execution": self.execution,
            "rub_per_usdt": self.rub_per_usdt,
            "dataset_fingerprint": self.dataset_fingerprint,
            "resource_policy": self.resource_policy,
            "code_build_fingerprint": self.code_build_fingerprint,
            "seed": self.seed,
        }

    def _phase_6_5_identity_payload(self) -> dict[str, Any]:
        """Identity compatibility for immutable specs persisted before 6.6 fields."""
        payload = self.identity_payload()
        payload["resource_policy"] = self.resource_policy.model_dump(
            include={
                "max_workers",
                "batch_size",
                "max_rss_mb",
                "max_average_cpu_percent",
                "disk_output_limit_mb",
                "checkpoint_after_each_run",
                "compact_logging",
                "gpu_enabled",
            }
        )
        return payload

    def _phase_6_6_identity_payload(self) -> dict[str, Any]:
        """Identity compatibility before compact-audit resource fields."""
        payload = self.identity_payload()
        payload["resource_policy"] = self.resource_policy.model_dump(
            exclude={
                "cold_archive_limit_mb",
                "minimum_free_disk_reserve_mb",
                "audit_write_buffer_rows",
            }
        )
        return payload


def make_experiment_spec(
    *,
    name: str,
    created_at: datetime,
    strategy_version: str,
    strategy_config: dict[str, Any],
    risk_config: dict[str, Any],
    symbols: tuple[Symbol, ...],
    periods: tuple[ExperimentPeriod, ...],
    starting_capital_rub: Decimal,
    execution: ExecutionAssumptions,
    rub_per_usdt: Decimal,
    resource_policy: ResourcePolicy = ResourcePolicy(),
    warmup_candles: int = 500,
    code_build_fingerprint: str = "working-tree-unknown",
    seed: int = 0,
    experiment_version: str = "experiment-v1",
    strategy_id: str = "deterministic-baseline",
) -> ExperimentSpec:
    strategy_fingerprint = fingerprint(strategy_config)
    risk_fingerprint = fingerprint(risk_config)
    dataset_fingerprint = fingerprint(
        [
            {
                "period_id": item.period_id,
                "dataset_fingerprint": item.dataset_fingerprint,
            }
            for item in periods
        ]
    )
    identity = {
        "name": name,
        "created_at": created_at,
        "experiment_version": experiment_version,
        "strategy_id": strategy_id,
        "strategy_version": strategy_version,
        "strategy_config_fingerprint": strategy_fingerprint,
        "risk_config_fingerprint": risk_fingerprint,
        "symbols": symbols,
        "periods": periods,
        "warmup_candles": warmup_candles,
        "starting_capital_rub": starting_capital_rub,
        "execution": execution,
        "rub_per_usdt": rub_per_usdt,
        "dataset_fingerprint": dataset_fingerprint,
        "resource_policy": resource_policy,
        "code_build_fingerprint": code_build_fingerprint,
        "seed": seed,
    }
    return ExperimentSpec(
        experiment_id=deterministic_id("experiment", identity),
        experiment_version=experiment_version,
        name=name,
        created_at=created_at,
        strategy_id=strategy_id,
        strategy_version=strategy_version,
        strategy_config=strategy_config,
        strategy_config_fingerprint=strategy_fingerprint,
        risk_config=risk_config,
        risk_config_fingerprint=risk_fingerprint,
        symbols=symbols,
        periods=periods,
        warmup_candles=warmup_candles,
        starting_capital_rub=starting_capital_rub,
        execution=execution,
        rub_per_usdt=rub_per_usdt,
        dataset_fingerprint=dataset_fingerprint,
        resource_policy=resource_policy,
        code_build_fingerprint=code_build_fingerprint,
        seed=seed,
    )


class GateDiagnostics(BaseModel):
    model_config = ConfigDict(frozen=True)

    evaluated_states: int = Field(ge=0)
    scanner_gate_passed: int = Field(ge=0)
    momentum_passed: int = Field(ge=0)
    trend_passed: int = Field(ge=0)
    volume_passed: int = Field(ge=0)
    volatility_passed: int = Field(ge=0)
    rsi_passed: int = Field(ge=0)
    structure_passed: int = Field(ge=0)
    confirmation_distribution: dict[str, int]
    valid_open_setups: int = Field(ge=0)
    risk_approved: int = Field(ge=0)
    risk_reduced: int = Field(ge=0)
    risk_rejected: int = Field(ge=0)
    blocker_counts: dict[str, int]


class ExperimentMetrics(BaseModel):
    model_config = ConfigDict(frozen=True)

    starting_equity_rub: Decimal
    ending_equity_rub: Decimal
    absolute_return_rub: Decimal
    percentage_return: Decimal
    gross_pnl_rub: Decimal
    gross_profit_rub: Decimal = Field(ge=0)
    gross_loss_rub: Decimal = Field(ge=0)
    net_pnl_rub: Decimal
    fees_rub: Decimal = Field(ge=0)
    spread_slippage_costs_rub: Decimal = Field(ge=0)
    trade_count: int = Field(ge=0)
    win_count: int = Field(ge=0)
    loss_count: int = Field(ge=0)
    win_rate: Decimal | None = Field(default=None, ge=0, le=1)
    gross_expectancy_rub: Decimal | None = None
    net_expectancy_after_fees_rub: Decimal | None = None
    # Read-only compatibility for persisted Phase 6.5-6.7A reports. New
    # serialization deliberately omits this ambiguous name.
    expectancy_rub: Decimal | None = Field(default=None, exclude=True, repr=False)
    average_win_rub: Decimal | None = None
    average_loss_rub: Decimal | None = None
    largest_win_rub: Decimal | None = None
    largest_loss_rub: Decimal | None = None
    profit_factor: Decimal | None = Field(default=None, ge=0)
    max_drawdown_rub: Decimal = Field(ge=0)
    max_drawdown_pct: Decimal = Field(ge=0)
    average_drawdown_rub: Decimal = Field(ge=0)
    recovery_time: timedelta | None = None
    exposure_ratio: Decimal = Field(ge=0, le=1)
    turnover_rub: Decimal = Field(ge=0)
    average_holding_time: timedelta | None = None
    median_holding_time: timedelta | None = None
    decisions: DecisionCounts
    risk_approved: int = Field(ge=0)
    risk_reduced: int = Field(ge=0)
    risk_rejected: int = Field(ge=0)

    @model_validator(mode="before")
    @classmethod
    def explicit_expectancy_semantics(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        payload = dict(value)
        trade_count = int(payload.get("trade_count") or 0)
        legacy = payload.get("expectancy_rub")
        if payload.get("gross_expectancy_rub") is None and trade_count:
            gross_pnl = payload.get("gross_pnl_rub")
            payload["gross_expectancy_rub"] = (
                legacy
                if legacy is not None
                else Decimal(str(gross_pnl)) / Decimal(trade_count)
            )
        if payload.get("net_expectancy_after_fees_rub") is None and trade_count:
            payload["net_expectancy_after_fees_rub"] = Decimal(
                str(payload["net_pnl_rub"])
            ) / Decimal(trade_count)
        if legacy is None:
            payload["expectancy_rub"] = payload.get("gross_expectancy_rub")
        return payload


class ResourceObservation(BaseModel):
    model_config = ConfigDict(frozen=True)

    observed_at: datetime
    elapsed_seconds: float = Field(ge=0)
    rss_mb: float | None = Field(default=None, ge=0)
    peak_rss_mb: float | None = Field(default=None, ge=0)
    average_cpu_percent: float = Field(ge=0)
    temperature_celsius: float | None = None
    temperature_monitoring_unavailable: bool = True
    paused_by_guard: bool = False
    pause_reason: str | None = None
    soft_limit_exceeded: bool = False
    soft_limit_reasons: tuple[str, ...] = ()
    disk_free_mb: float | None = Field(default=None, ge=0)
    minimum_free_disk_reserve_mb: int | None = Field(default=None, ge=0)


class RunCheckpoint(BaseModel):
    model_config = ConfigDict(frozen=True)

    checkpoint_version: str = "run-checkpoint-v1"
    run_id: str
    replay_session_id: str
    dataset_fingerprint: str = Field(min_length=64, max_length=64)
    dataset_manifest_fingerprint: str | None = Field(
        default=None, min_length=64, max_length=64
    )
    source_cursor: ReplaySourceCursor | None = None
    strategy_config_fingerprint: str = Field(min_length=64, max_length=64)
    risk_config_fingerprint: str = Field(min_length=64, max_length=64)
    current_simulation_time: datetime
    total_steps: int = Field(ge=0)
    completed_steps: int = Field(ge=0)
    metrics_state: dict[str, Any]
    gate_state: dict[str, Any]
    account_state_fingerprint: str = Field(min_length=64, max_length=64)
    created_at: datetime
    checkpoint_fingerprint: str = Field(min_length=64, max_length=64)

    def identity_payload(self) -> dict[str, Any]:
        excluded = {"checkpoint_fingerprint"}
        # Compatibility with Phase 6.6 checkpoints: absent 6.7 fields must not
        # alter their already-persisted identity payload.
        if self.dataset_manifest_fingerprint is None:
            excluded.add("dataset_manifest_fingerprint")
        if self.source_cursor is None:
            excluded.add("source_cursor")
        return self.model_dump(mode="python", exclude=excluded)

    @model_validator(mode="after")
    def valid_checkpoint(self) -> "RunCheckpoint":
        if self.completed_steps > self.total_steps:
            raise ValueError("checkpoint completed_steps exceeds total_steps")
        if fingerprint(self.identity_payload()) != self.checkpoint_fingerprint:
            raise ValueError("run checkpoint fingerprint mismatch")
        return self


class RunProgress(BaseModel):
    model_config = ConfigDict(frozen=True)

    run_id: str
    experiment_id: str
    monster_id: str
    period_id: str
    state: RunProgressState
    started_at: datetime | None = None
    updated_at: datetime
    current_simulation_time: datetime | None = None
    total_steps: int = Field(ge=0)
    completed_steps: int = Field(ge=0)
    progress_pct: Decimal = Field(ge=0, le=100)
    current_symbol: Symbol | None = None
    latest_checkpoint: RunCheckpoint | None = None
    resource: ResourceObservation | None = None
    last_error: str | None = None
    estimated_remaining_steps: int = Field(ge=0)
    eta_seconds: float | None = Field(default=None, ge=0)


def make_run_checkpoint(**values: Any) -> RunCheckpoint:
    payload = {"checkpoint_version": "run-checkpoint-v1", **values}
    for optional_6_7_field in (
        "dataset_manifest_fingerprint",
        "source_cursor",
    ):
        if payload.get(optional_6_7_field) is None:
            payload.pop(optional_6_7_field, None)
    return RunCheckpoint(
        **payload,
        checkpoint_fingerprint=fingerprint(payload),
    )


class IntegrityEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    event_id: str
    experiment_id: str
    run_id: str | None = None
    monster_id: str | None = None
    event_type: IntegrityViolationType
    severity: IntegritySeverity
    detected_at: datetime
    details: dict[str, Any] = Field(default_factory=dict)


class IntegrityResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    disposition: IntegrityDisposition
    events: tuple[IntegrityEvent, ...] = ()
    penalty: Decimal = Field(default=Decimal("0"), ge=0)


class ExperimentRunResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    run_id: str
    attempt: int = Field(default=1, ge=1)
    experiment_id: str
    monster_id: str
    replay_session_id: str | None
    period: ExperimentPeriod
    status: RunStatus
    metrics: ExperimentMetrics | None = None
    controls: tuple[ControlBaseline, ...] = ()
    gate_diagnostics: GateDiagnostics | None = None
    integrity: IntegrityResult
    resource: ResourceObservation | None = None
    decision_sequence_fingerprint: str | None = None
    result_fingerprint: str | None = None
    failure: str | None = None


class ExperimentCheckpoint(BaseModel):
    model_config = ConfigDict(frozen=True)

    completed_run_ids: tuple[str, ...] = ()
    next_work_item_index: int = Field(default=0, ge=0)
    updated_at: datetime
    resource: ResourceObservation | None = None


class ExperimentRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    spec: ExperimentSpec
    status: ExperimentStatus
    checkpoint: ExperimentCheckpoint | None = None
    aggregate_report: AggregateReport | None = None
    result_fingerprint: str | None = None
    failure: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None


class AggregateReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    run_count: int = Field(ge=0)
    median_return: Decimal | None = None
    average_return: Decimal | None = None
    worst_period_id: str | None = None
    best_period_id: str | None = None
    median_max_drawdown_pct: Decimal | None = None
    worst_max_drawdown_pct: Decimal | None = None
    profitable_periods_pct: Decimal | None = Field(default=None, ge=0, le=1)
    losing_periods_pct: Decimal | None = Field(default=None, ge=0, le=1)
    total_trades: int = Field(ge=0)
    median_trades_per_run: Decimal | None = None
    aggregate_gross_expectancy_rub: Decimal | None = None
    aggregate_net_expectancy_after_fees_rub: Decimal | None = None
    # Compatibility input for reports persisted before the expectancy split.
    aggregate_expectancy_rub: Decimal | None = Field(
        default=None, exclude=True, repr=False
    )
    aggregate_profit_factor: Decimal | None = Field(default=None, ge=0)
    return_standard_deviation: Decimal | None = Field(default=None, ge=0)
    return_range: Decimal | None = Field(default=None, ge=0)
    total_turnover_rub: Decimal = Field(default=Decimal("0"), ge=0)
    total_costs_rub: Decimal = Field(default=Decimal("0"), ge=0)
    turnover_ratio: Decimal | None = Field(default=None, ge=0)
    cost_ratio: Decimal | None = Field(default=None, ge=0)
    runs: tuple[ExperimentRunResult, ...] = ()

    @model_validator(mode="before")
    @classmethod
    def explicit_expectancy_semantics(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        payload = dict(value)
        total_trades = int(payload.get("total_trades") or 0)
        legacy = payload.get("aggregate_expectancy_rub")
        if payload.get("aggregate_gross_expectancy_rub") is None and legacy is not None:
            payload["aggregate_gross_expectancy_rub"] = legacy
        if (
            payload.get("aggregate_net_expectancy_after_fees_rub") is None
            and total_trades
        ):
            net_pnl = Decimal("0")
            found_metrics = False
            for run in payload.get("runs") or ():
                if isinstance(run, BaseModel):
                    run = run.model_dump(mode="python")
                if not isinstance(run, dict) or not isinstance(run.get("metrics"), dict):
                    continue
                net_pnl += Decimal(str(run["metrics"]["net_pnl_rub"]))
                found_metrics = True
            if found_metrics:
                payload["aggregate_net_expectancy_after_fees_rub"] = (
                    net_pnl / Decimal(total_trades)
                )
        if legacy is None:
            payload["aggregate_expectancy_rub"] = payload.get(
                "aggregate_gross_expectancy_rub"
            )
        return payload


class PopulationMember(BaseModel):
    model_config = ConfigDict(frozen=True)

    monster_id: str = Field(min_length=1, max_length=100)
    strategy_id: str
    strategy_version: str
    strategy_config: dict[str, Any]
    config_fingerprint: str = Field(min_length=64, max_length=64)
    parent_metadata: dict[str, Any] = Field(default_factory=dict)
    generation: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def valid_fingerprint(self) -> "PopulationMember":
        if fingerprint(self.strategy_config) != self.config_fingerprint:
            raise ValueError("population member config fingerprint mismatch")
        return self


class PopulationSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    population_id: str
    members: tuple[PopulationMember, ...]
    experiment: ExperimentSpec

    @model_validator(mode="after")
    def isolated_members(self) -> "PopulationSpec":
        if not self.members or len({item.monster_id for item in self.members}) != len(
            self.members
        ):
            raise ValueError("population members must be non-empty and unique")
        expected = deterministic_id(
            "population",
            {
                "experiment_id": self.experiment.experiment_id,
                "members": self.members,
            },
        )
        if self.population_id != expected:
            raise ValueError("population_id does not match immutable population")
        # Pydantic's frozen flag does not recursively freeze nested dictionaries,
        # and model_copy() may retain aliases. Give every member an independent
        # validated config object so a mutation attempt cannot affect a sibling.
        isolated = tuple(
            PopulationMember.model_validate(item.model_dump(mode="python"))
            for item in self.members
        )
        object.__setattr__(self, "members", isolated)
        return self


class PopulationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    population_id: str
    member_results: dict[str, tuple[ExperimentRunResult, ...]]
    aggregate_reports: dict[str, AggregateReport]
    result_fingerprint: str


class FitnessPolicy(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: str = "fitness-foundation-v1"
    return_weight: Decimal = Decimal("1")
    drawdown_penalty_weight: Decimal = Decimal("1")
    ruin_penalty_weight: Decimal = Decimal("10")
    instability_penalty_weight: Decimal = Decimal("0.5")
    turnover_penalty_weight: Decimal = Decimal("0.1")
    cost_penalty_weight: Decimal = Decimal("0.2")
    integrity_penalty_weight: Decimal = Decimal("10")
    survival_weight: Decimal = Decimal("1")


class FitnessResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    policy_version: str
    total_score: Decimal | None
    return_score: Decimal
    drawdown_penalty: Decimal
    ruin_penalty: Decimal
    instability_penalty: Decimal
    turnover_penalty: Decimal
    cost_penalty: Decimal
    integrity_penalty: Decimal
    survival_score: Decimal
    disqualified: bool
    raw_metrics: AggregateReport


class SurvivalPolicy(BaseModel):
    model_config = ConfigDict(frozen=True)

    conceptual_starting_life_rub: Decimal = Field(default=Decimal("100000"), gt=0)
    caution_equity_ratio: Decimal = Field(default=Decimal("0.90"), gt=0, le=1)
    defensive_equity_ratio: Decimal = Field(default=Decimal("0.75"), gt=0, le=1)
    survival_equity_ratio: Decimal = Field(default=Decimal("0.50"), gt=0, le=1)
    critical_equity_ratio: Decimal = Field(default=Decimal("0.25"), gt=0, le=1)
    ruin_equity_ratio: Decimal = Field(default=Decimal("0.05"), ge=0, le=1)

    @model_validator(mode="after")
    def ordered_thresholds(self) -> "SurvivalPolicy":
        if not (
            self.ruin_equity_ratio
            < self.critical_equity_ratio
            < self.survival_equity_ratio
            < self.defensive_equity_ratio
            < self.caution_equity_ratio
        ):
            raise ValueError("survival thresholds must be strictly increasing")
        return self


class SurvivalResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    state: LifeState
    equity_rub: Decimal
    equity_ratio: Decimal
    ruin_threshold_rub: Decimal
    changes_risk_policy: bool = False
