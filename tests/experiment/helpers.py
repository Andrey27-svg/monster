from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from monster.decision.repository import InMemoryDecisionRepository
from monster.experiment.fingerprint import deterministic_id, fingerprint
from monster.experiment.models import (
    DatasetRole,
    ExperimentPeriod,
    PopulationMember,
    PopulationSpec,
    ResourcePolicy,
    make_experiment_spec,
)
from monster.experiment.repository import InMemoryExperimentRepository
from monster.experiment.resource import ResourceGovernor
from monster.experiment.runner import ExperimentRunner
from monster.paper.repository import InMemoryPaperRepository
from monster.replay.session import InMemoryReplaySessionStore
from monster.replay.source import ReplayDataset
from monster.risk.service import InMemoryRiskRepository
from monster.scanner.scoring import OpportunityScorer
from monster.scanner.service import ScannerService
from tests.decision.test_replay import replay_decision_policy
from tests.replay.helpers import make_replay_candles, make_replay_config
from tests.risk.helpers import liberal_policy


CREATED_AT = datetime(2026, 1, 1, tzinfo=UTC)


def make_experiment(*, minutes: int = 6, name: str = "experiment-test"):
    config = make_replay_config(minutes=minutes, seed=65)
    dataset = ReplayDataset(
        config,
        {config.symbols[0]: make_replay_candles(config)},
    )
    period = ExperimentPeriod(
        period_id="train-1",
        start_time=config.start_time,
        end_time=config.end_time,
        evaluation_role=DatasetRole.TRAIN,
        dataset_fingerprint=dataset.fingerprint,
    )
    decision_policy = replay_decision_policy()
    risk_policy = liberal_policy()
    spec = make_experiment_spec(
        name=name,
        created_at=CREATED_AT,
        strategy_version=decision_policy.config.version,
        strategy_config=decision_policy.config.model_dump(mode="json"),
        risk_config=risk_policy.config.model_dump(mode="json"),
        symbols=config.symbols,
        periods=(period,),
        starting_capital_rub=Decimal("1000"),
        execution=config.execution,
        rub_per_usdt=config.rub_per_usdt,
        warmup_candles=config.warmup_candles,
        resource_policy=ResourcePolicy(
            max_workers=1,
            batch_size=2,
            max_rss_mb=8192,
            max_average_cpu_percent=100,
        ),
        code_build_fingerprint="test-build",
        seed=config.seed,
    )
    member = PopulationMember(
        monster_id="monster-a",
        strategy_id=spec.strategy_id,
        strategy_version=spec.strategy_version,
        strategy_config=spec.strategy_config,
        config_fingerprint=spec.strategy_config_fingerprint,
    )
    population = PopulationSpec(
        population_id=deterministic_id(
            "population",
            {"experiment_id": spec.experiment_id, "members": (member,)},
        ),
        members=(member,),
        experiment=spec,
    )
    return spec, dataset, population


def make_runner(*, minutes: int = 6, population_size: int = 1):
    spec, dataset, population = make_experiment(minutes=minutes)
    if population_size > 1:
        members = tuple(
            population.members[0].model_copy(update={"monster_id": f"monster-{index}"})
            for index in range(population_size)
        )
        population = PopulationSpec(
            population_id=deterministic_id(
                "population",
                {"experiment_id": spec.experiment_id, "members": members},
            ),
            members=members,
            experiment=spec,
        )
    experiments = InMemoryExperimentRepository()
    decisions = InMemoryDecisionRepository()
    papers: dict[str, InMemoryPaperRepository] = {}

    def paper_factory(account_id: str):
        return papers.setdefault(
            account_id, InMemoryPaperRepository(account_id=account_id)
        )

    runner = ExperimentRunner(
        spec=spec,
        datasets={spec.periods[0].period_id: dataset},
        scanner=ScannerService(OpportunityScorer()),
        risk_policy=liberal_policy(),
        experiments=experiments,
        decisions=decisions,
        risk_repository=InMemoryRiskRepository(),
        paper_repository_factory=paper_factory,
        replay_store=InMemoryReplaySessionStore(),
        governor=ResourceGovernor(spec.resource_policy),
    )
    return runner, population, experiments, decisions, papers
