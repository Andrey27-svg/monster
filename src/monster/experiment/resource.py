from __future__ import annotations

import asyncio
import os
import shutil
import sys
import time
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from typing import TypeVar

from monster.experiment.models import ResourceObservation, ResourcePolicy


T = TypeVar("T")
R = TypeVar("R")
ESTIMATED_COMPACT_AUDIT_ROW_BYTES = 3072
ESTIMATED_COLD_ARCHIVE_ROW_BYTES = 640


class ResourceLimitExceeded(RuntimeError):
    def __init__(self, observation: ResourceObservation) -> None:
        super().__init__(observation.pause_reason or "resource limit exceeded")
        self.observation = observation


class ResourceGovernor:
    """Conservative in-process governor; no GPU or worker processes are used."""

    def __init__(self, policy: ResourcePolicy) -> None:
        self.policy = policy
        self._wall_started = time.perf_counter()
        self._cpu_started = time.process_time()
        self._peak_rss_mb: float | None = None
        self._pause_requested = False
        self._stop_requested = False

    @property
    def pause_requested(self) -> bool:
        return self._pause_requested

    @property
    def stop_requested(self) -> bool:
        return self._stop_requested

    def request_pause(self) -> None:
        self._pause_requested = True

    def request_stop(self) -> None:
        self._stop_requested = True

    def observe(self) -> ResourceObservation:
        elapsed = max(0.000001, time.perf_counter() - self._wall_started)
        cpu_elapsed = max(0.0, time.process_time() - self._cpu_started)
        logical_cpus = max(1, os.cpu_count() or 1)
        cpu_percent = min(100.0, cpu_elapsed / elapsed / logical_cpus * 100.0)
        rss_mb = _rss_mb()
        try:
            disk_free_mb = shutil.disk_usage(os.getcwd()).free / (1024 * 1024)
        except OSError:
            disk_free_mb = None
        if rss_mb is not None:
            self._peak_rss_mb = max(self._peak_rss_mb or rss_mb, rss_mb)
        pause_reason = None
        soft_reasons = []
        if self._stop_requested:
            pause_reason = "stop_requested"
        elif self._pause_requested:
            pause_reason = "pause_requested"
        elif rss_mb is not None and rss_mb > self.policy.max_rss_mb:
            pause_reason = "rss_limit_exceeded"
        elif cpu_percent > self.policy.max_average_cpu_percent:
            pause_reason = "average_cpu_limit_exceeded"
        elif (
            disk_free_mb is not None
            and disk_free_mb < self.policy.minimum_free_disk_reserve_mb
        ):
            pause_reason = "minimum_free_disk_reserve_breached"
        if rss_mb is not None and rss_mb > self.policy.rss_soft_limit_mb:
            soft_reasons.append("rss_soft_limit_exceeded")
        if cpu_percent > self.policy.cpu_soft_limit_percent:
            soft_reasons.append("cpu_soft_limit_exceeded")
        return ResourceObservation(
            observed_at=datetime.now(UTC),
            elapsed_seconds=elapsed,
            rss_mb=rss_mb,
            peak_rss_mb=self._peak_rss_mb,
            average_cpu_percent=cpu_percent,
            temperature_celsius=None,
            temperature_monitoring_unavailable=True,
            paused_by_guard=pause_reason is not None,
            pause_reason=pause_reason,
            soft_limit_exceeded=bool(soft_reasons),
            soft_limit_reasons=tuple(soft_reasons),
            disk_free_mb=disk_free_mb,
            minimum_free_disk_reserve_mb=(
                self.policy.minimum_free_disk_reserve_mb
            ),
        )

    def ensure_within_limits(self) -> ResourceObservation:
        observation = self.observe()
        if observation.paused_by_guard:
            raise ResourceLimitExceeded(observation)
        return observation

    def ensure_estimated_output(self, estimated_bytes: int) -> None:
        limit = self.policy.disk_output_limit_mb * 1024 * 1024
        if estimated_bytes <= limit:
            return
        observation = self.observe().model_copy(
            update={
                "paused_by_guard": True,
                "pause_reason": "estimated_disk_output_limit_exceeded",
            }
        )
        raise ResourceLimitExceeded(observation)

    def ensure_estimated_audit_storage(
        self,
        *,
        hot_bytes: int,
        cold_archive_bytes: int = 0,
        write_buffer_bytes: int = 0,
    ) -> None:
        hot_limit = self.policy.disk_output_limit_mb * 1024 * 1024
        cold_limit = self.policy.cold_archive_limit_mb * 1024 * 1024
        write_buffer_limit = (
            self.policy.audit_write_buffer_rows * ESTIMATED_COMPACT_AUDIT_ROW_BYTES
        )
        reason = None
        if hot_bytes > hot_limit:
            reason = "estimated_hot_audit_limit_exceeded"
        elif cold_archive_bytes > cold_limit:
            reason = "estimated_cold_archive_limit_exceeded"
        elif write_buffer_bytes > write_buffer_limit:
            reason = "estimated_audit_write_buffer_limit_exceeded"
        try:
            free_bytes = shutil.disk_usage(os.getcwd()).free
        except OSError:
            free_bytes = None
        reserve = self.policy.minimum_free_disk_reserve_mb * 1024 * 1024
        if (
            reason is None
            and free_bytes is not None
            and free_bytes - hot_bytes - cold_archive_bytes - write_buffer_bytes
            < reserve
        ):
            reason = "estimated_free_disk_reserve_breached"
        if reason is None:
            return
        observation = self.observe().model_copy(
            update={"paused_by_guard": True, "pause_reason": reason}
        )
        raise ResourceLimitExceeded(observation)

    def ensure_estimated_memory(self, estimated_bytes: int) -> None:
        """Fail before creating a replay working set larger than the hard RSS cap."""
        limit = self.policy.max_rss_mb * 1024 * 1024
        if estimated_bytes <= limit:
            return
        observation = self.observe().model_copy(
            update={
                "paused_by_guard": True,
                "pause_reason": "estimated_rss_limit_exceeded",
            }
        )
        raise ResourceLimitExceeded(observation)

    async def adaptive_pause_if_needed(self) -> ResourceObservation:
        observation = self.ensure_within_limits()
        if observation.soft_limit_exceeded and self.policy.adaptive_pause_seconds:
            await asyncio.sleep(self.policy.adaptive_pause_seconds)
        return observation

    def batches(self, items: Sequence[T]) -> tuple[tuple[T, ...], ...]:
        size = self.policy.batch_size
        return tuple(tuple(items[index : index + size]) for index in range(0, len(items), size))

    async def run_batch(
        self, items: Sequence[T], worker: Callable[[T], Awaitable[R]]
    ) -> list[R]:
        semaphore = asyncio.Semaphore(self.policy.max_workers)

        async def guarded(item: T) -> R:
            async with semaphore:
                await self.adaptive_pause_if_needed()
                return await worker(item)

        return list(await asyncio.gather(*(guarded(item) for item in items)))


def _rss_mb() -> float | None:
    if sys.platform == "win32":
        return _windows_rss_mb()
    try:
        import resource

        value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        divisor = 1024 if sys.platform != "darwin" else 1024 * 1024
        return float(value) / divisor
    except (ImportError, OSError, ValueError):
        return None


def _windows_rss_mb() -> float | None:
    try:
        import ctypes
        from ctypes import wintypes

        class ProcessMemoryCounters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        kernel32.GetCurrentProcess.argtypes = []
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        get_memory = psapi.GetProcessMemoryInfo
        get_memory.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(ProcessMemoryCounters),
            wintypes.DWORD,
        ]
        get_memory.restype = wintypes.BOOL
        counters = ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        process = kernel32.GetCurrentProcess()
        success = get_memory(process, ctypes.byref(counters), counters.cb)
        return counters.WorkingSetSize / (1024 * 1024) if success else None
    except (AttributeError, OSError, ValueError):
        return None
