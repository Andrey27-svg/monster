"""Isolated deterministic alternative-strategy research pack."""

from monster.strategy_research.configs import preregistered_strategies
from monster.strategy_research.runner import StrategyResearchRunner

__all__ = ["StrategyResearchRunner", "preregistered_strategies"]
