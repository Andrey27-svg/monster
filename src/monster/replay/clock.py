from __future__ import annotations

from datetime import UTC, datetime, timedelta


class SimulationClock:
    """Explicit market-time source for replay; it never reads wall-clock time."""

    def __init__(
        self,
        *,
        start_time: datetime,
        end_time: datetime,
        step: timedelta = timedelta(minutes=1),
        playback_speed: float = 0.0,
    ) -> None:
        if start_time.tzinfo is None or end_time.tzinfo is None:
            raise ValueError("simulation timestamps must be timezone-aware")
        self.start_time = start_time.astimezone(UTC)
        self.end_time = end_time.astimezone(UTC)
        if self.start_time >= self.end_time:
            raise ValueError("simulation start must be before end")
        if step <= timedelta(0):
            raise ValueError("simulation step must be positive")
        if playback_speed < 0:
            raise ValueError("playback speed metadata cannot be negative")
        self.step = step
        self.playback_speed = playback_speed
        self.current_time = self.start_time
        self.steps = 0

    @property
    def finished(self) -> bool:
        return self.current_time >= self.end_time

    def advance(self) -> datetime:
        if self.finished:
            raise StopIteration("simulation has reached end_time")
        self.current_time = min(self.current_time + self.step, self.end_time)
        self.steps += 1
        return self.current_time

    def reset(self) -> None:
        self.current_time = self.start_time
        self.steps = 0

    def restore(self, *, current_time: datetime, steps: int) -> None:
        restored = current_time.astimezone(UTC)
        if steps < 0:
            raise ValueError("simulation steps cannot be negative")
        expected = min(self.start_time + self.step * steps, self.end_time)
        if restored != expected:
            raise ValueError("simulation checkpoint time/step mismatch")
        self.current_time = restored
        self.steps = steps
