from __future__ import annotations

from monster.common.config import Settings
from monster.experiment.models import ResourcePolicy


def resource_policy_from_settings(settings: Settings) -> ResourcePolicy:
    return ResourcePolicy(
        max_workers=settings.experiment_max_workers,
        batch_size=settings.experiment_batch_size,
        max_rss_mb=settings.experiment_max_rss_mb,
        rss_soft_limit_mb=settings.experiment_rss_soft_limit_mb,
        max_average_cpu_percent=settings.experiment_max_average_cpu_percent,
        cpu_soft_limit_percent=settings.experiment_cpu_soft_limit_percent,
        disk_output_limit_mb=settings.experiment_disk_output_limit_mb,
        cold_archive_limit_mb=settings.experiment_cold_archive_limit_mb,
        minimum_free_disk_reserve_mb=(
            settings.experiment_minimum_free_disk_reserve_mb
        ),
        audit_write_buffer_rows=settings.experiment_audit_write_buffer_rows,
        cache_max_entries=settings.experiment_cache_max_entries,
        checkpoint_interval_steps=settings.experiment_checkpoint_interval_steps,
        progress_interval_steps=settings.experiment_progress_interval_steps,
        adaptive_pause_seconds=settings.experiment_adaptive_pause_seconds,
    )
