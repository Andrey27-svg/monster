from __future__ import annotations

from monster.replay.models import ReplayConfig
from monster.replay.source import ReplayMarketDataset


class SharedReplayDatasetSource:
    """Shares one immutable bounded dataset across isolated Monster policies."""

    def __init__(self, dataset: ReplayMarketDataset) -> None:
        self.dataset = dataset

    async def load(self, config: ReplayConfig) -> ReplayMarketDataset:
        expected = self.dataset.config
        if (
            config.start_time != expected.start_time
            or config.end_time != expected.end_time
            or config.symbols != expected.symbols
            or config.timeframe != expected.timeframe
            or config.warmup_candles != expected.warmup_candles
        ):
            raise ValueError("shared dataset config mismatch")
        return self.dataset
