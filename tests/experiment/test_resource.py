from __future__ import annotations

import asyncio
import sys
from collections import namedtuple

import pytest

import monster.experiment.resource as resource_module
from monster.experiment.models import ResourcePolicy
from monster.experiment.resource import ResourceGovernor, ResourceLimitExceeded, _rss_mb
from monster.replay.models import HistoricalReplayMode
from scripts.run_experiment import _ensure_dataset_memory_estimate
from tests.replay.helpers import START, make_replay_config
from datetime import timedelta


def test_batch_size_is_respected() -> None:
    governor = ResourceGovernor(
        ResourcePolicy(batch_size=2, max_rss_mb=8192, max_average_cpu_percent=100)
    )

    assert governor.batches((1, 2, 3, 4, 5)) == ((1, 2), (3, 4), (5,))


async def test_max_workers_is_respected() -> None:
    governor = ResourceGovernor(
        ResourcePolicy(
            max_workers=2,
            batch_size=10,
            max_rss_mb=8192,
            max_average_cpu_percent=100,
        )
    )
    active = 0
    peak = 0

    async def worker(value: int) -> int:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        active -= 1
        return value

    assert await governor.run_batch((1, 2, 3, 4), worker) == [1, 2, 3, 4]
    assert peak == 2


def test_resource_guard_stops_gracefully() -> None:
    governor = ResourceGovernor(ResourcePolicy())
    governor.request_pause()

    with pytest.raises(ResourceLimitExceeded) as raised:
        governor.ensure_within_limits()

    assert raised.value.observation.paused_by_guard is True
    assert raised.value.observation.pause_reason == "pause_requested"


def test_disk_output_limit_is_enforced_before_run() -> None:
    governor = ResourceGovernor(ResourcePolicy(disk_output_limit_mb=16))

    with pytest.raises(ResourceLimitExceeded, match="estimated_disk"):
        governor.ensure_estimated_output(17 * 1024 * 1024)


def test_dataset_memory_estimate_is_enforced_before_materialization() -> None:
    governor = ResourceGovernor(ResourcePolicy(max_rss_mb=2048))

    with pytest.raises(ResourceLimitExceeded, match="estimated_rss"):
        governor.ensure_estimated_memory(2049 * 1024 * 1024)


def test_streaming_preflight_depends_on_window_not_period_length() -> None:
    one_day = make_replay_config(start=START, minutes=24 * 60)
    ninety_days = make_replay_config(start=START, minutes=90 * 24 * 60)
    policy = ResourcePolicy(max_rss_mb=8192, max_average_cpu_percent=100)

    one_day_bytes = _ensure_dataset_memory_estimate(
        [one_day],
        policy,
        source_mode=HistoricalReplayMode.STREAMING_SQL,
        prefetch_minutes=240,
    )
    ninety_day_bytes = _ensure_dataset_memory_estimate(
        [ninety_days],
        policy,
        source_mode=HistoricalReplayMode.STREAMING_SQL,
        prefetch_minutes=240,
    )

    assert ninety_day_bytes == one_day_bytes


def test_windows_rss_guard_has_a_real_measurement() -> None:
    if sys.platform == "win32":
        assert _rss_mb() is not None


async def test_soft_limit_throttles_without_pausing(monkeypatch) -> None:
    monkeypatch.setattr(resource_module, "_rss_mb", lambda: 1700.0)
    governor = ResourceGovernor(
        ResourcePolicy(
            rss_soft_limit_mb=1500,
            max_rss_mb=2000,
            max_average_cpu_percent=100,
            adaptive_pause_seconds=0,
        )
    )

    observation = await governor.adaptive_pause_if_needed()

    assert observation.soft_limit_exceeded is True
    assert observation.paused_by_guard is False
    assert "rss_soft_limit_exceeded" in observation.soft_limit_reasons


def test_hard_rss_limit_causes_graceful_pause(monkeypatch) -> None:
    monkeypatch.setattr(resource_module, "_rss_mb", lambda: 2100.0)
    governor = ResourceGovernor(
        ResourcePolicy(
            rss_soft_limit_mb=1500,
            max_rss_mb=2000,
            max_average_cpu_percent=100,
        )
    )

    with pytest.raises(ResourceLimitExceeded) as raised:
        governor.ensure_within_limits()

    assert raised.value.observation.pause_reason == "rss_limit_exceeded"


def test_compact_audit_preflight_has_separate_hot_cold_and_disk_guards(
    monkeypatch,
) -> None:
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(
        resource_module.shutil,
        "disk_usage",
        lambda _: usage(1000, 100, 900 * 1024 * 1024),
    )
    governor = ResourceGovernor(
        ResourcePolicy(
            disk_output_limit_mb=100,
            cold_archive_limit_mb=50,
            minimum_free_disk_reserve_mb=800,
        )
    )

    governor.ensure_estimated_audit_storage(
        hot_bytes=40 * 1024 * 1024,
        cold_archive_bytes=20 * 1024 * 1024,
        write_buffer_bytes=1024,
    )
    with pytest.raises(ResourceLimitExceeded) as raised:
        governor.ensure_estimated_audit_storage(
            hot_bytes=80 * 1024 * 1024,
            cold_archive_bytes=30 * 1024 * 1024,
        )

    assert raised.value.observation.pause_reason == "estimated_free_disk_reserve_breached"


def test_compact_audit_write_buffer_has_an_independent_bound() -> None:
    governor = ResourceGovernor(
        ResourcePolicy(
            disk_output_limit_mb=100,
            cold_archive_limit_mb=100,
            minimum_free_disk_reserve_mb=512,
            audit_write_buffer_rows=10,
        )
    )

    with pytest.raises(ResourceLimitExceeded) as raised:
        governor.ensure_estimated_audit_storage(
            hot_bytes=0,
            cold_archive_bytes=0,
            write_buffer_bytes=10 * 3072 + 1,
        )

    assert raised.value.observation.pause_reason == "estimated_audit_write_buffer_limit_exceeded"
