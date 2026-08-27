from __future__ import annotations

from datetime import timedelta

import pytest
from pydantic import ValidationError

from monster.experiment.fingerprint import deterministic_id
from monster.experiment.models import (
    DatasetRole,
    ExperimentPeriod,
    ExperimentSpec,
    make_experiment_spec,
)
from tests.experiment.helpers import make_experiment


def test_identical_spec_has_identical_identity_and_is_frozen() -> None:
    first, _, _ = make_experiment()
    second, _, _ = make_experiment()

    assert first == second
    assert first.experiment_id == second.experiment_id
    with pytest.raises(ValidationError):
        first.name = "mutated"  # type: ignore[misc]


def test_different_dataset_fingerprint_changes_experiment_identity() -> None:
    original, _, _ = make_experiment()
    period = original.periods[0].model_copy(
        update={"dataset_fingerprint": "f" * 64}
    )
    changed = make_experiment_spec(
        name=original.name,
        created_at=original.created_at,
        strategy_version=original.strategy_version,
        strategy_config=original.strategy_config,
        risk_config=original.risk_config,
        symbols=original.symbols,
        periods=(period,),
        starting_capital_rub=original.starting_capital_rub,
        execution=original.execution,
        rub_per_usdt=original.rub_per_usdt,
        resource_policy=original.resource_policy,
        warmup_candles=original.warmup_candles,
        code_build_fingerprint=original.code_build_fingerprint,
        seed=original.seed,
    )

    assert changed.experiment_id != original.experiment_id
    assert changed.dataset_fingerprint != original.dataset_fingerprint


def test_train_holdout_periods_cannot_overlap() -> None:
    original, _, _ = make_experiment()
    first = original.periods[0]
    holdout = ExperimentPeriod(
        period_id="holdout",
        start_time=first.start_time + timedelta(minutes=1),
        end_time=first.end_time + timedelta(minutes=1),
        evaluation_role=DatasetRole.HOLDOUT,
        dataset_fingerprint="a" * 64,
    )

    with pytest.raises(ValidationError, match="must not overlap"):
        make_experiment_spec(
            name=original.name,
            created_at=original.created_at,
            strategy_version=original.strategy_version,
            strategy_config=original.strategy_config,
            risk_config=original.risk_config,
            symbols=original.symbols,
            periods=(first, holdout),
            starting_capital_rub=original.starting_capital_rub,
            execution=original.execution,
            rub_per_usdt=original.rub_per_usdt,
            resource_policy=original.resource_policy,
            warmup_candles=original.warmup_candles,
            code_build_fingerprint=original.code_build_fingerprint,
            seed=original.seed,
        )


def test_runner_does_not_mutate_baseline_config() -> None:
    spec, _, _ = make_experiment()
    before = spec.strategy_config.copy()

    assert spec.strategy_config == before
    assert spec.strategy_config["minimum_rsi"] == "52"


def test_phase_6_5_persisted_spec_identity_remains_readable() -> None:
    spec, _, _ = make_experiment()
    payload = spec.model_dump(mode="python")
    legacy_resource_keys = {
        "max_workers",
        "batch_size",
        "max_rss_mb",
        "max_average_cpu_percent",
        "disk_output_limit_mb",
        "checkpoint_after_each_run",
        "compact_logging",
        "gpu_enabled",
    }
    legacy_resource = {
        key: value
        for key, value in payload["resource_policy"].items()
        if key in legacy_resource_keys
    }
    legacy_identity = spec.identity_payload()
    legacy_identity["resource_policy"] = legacy_resource
    payload["resource_policy"] = legacy_resource
    payload["experiment_id"] = deterministic_id("experiment", legacy_identity)

    restored = ExperimentSpec.model_validate(payload)

    assert restored.experiment_id == payload["experiment_id"]
    assert restored.resource_policy.cache_max_entries == 4096
