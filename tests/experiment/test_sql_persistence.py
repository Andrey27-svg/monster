from __future__ import annotations

from sqlalchemy.ext.asyncio import create_async_engine

from monster.decision.repository import InMemoryDecisionRepository
from monster.experiment.models import ExperimentStatus, RunProgressState
from monster.experiment.runner import ExperimentRunner
from monster.paper.repository import InMemoryPaperRepository
from monster.replay.session import InMemoryReplaySessionStore
from monster.risk.service import InMemoryRiskRepository
from monster.scanner.scoring import OpportunityScorer
from monster.scanner.service import ScannerService
from monster.storage.database import Base, create_session_factory
from monster.storage.experiment import SQLAlchemyExperimentRepository
from monster.storage.models import (  # noqa: F401
    ExperimentIntegrityEventRow,
    ExperimentMetricRow,
    ExperimentRow,
    ExperimentRunProgressRow,
    ExperimentRunRow,
    PopulationMemberRow,
)
from tests.experiment.helpers import make_experiment
from tests.risk.helpers import liberal_policy


async def test_experiment_audit_survives_repository_restart() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = create_session_factory(engine)
    spec, dataset, population = make_experiment()
    repository = SQLAlchemyExperimentRepository(sessions)
    papers = {}
    runner = ExperimentRunner(
        spec=spec,
        datasets={spec.periods[0].period_id: dataset},
        scanner=ScannerService(OpportunityScorer()),
        risk_policy=liberal_policy(),
        experiments=repository,
        decisions=InMemoryDecisionRepository(),
        risk_repository=InMemoryRiskRepository(),
        paper_repository_factory=lambda account_id: papers.setdefault(
            account_id, InMemoryPaperRepository(account_id=account_id)
        ),
        replay_store=InMemoryReplaySessionStore(),
    )

    result = await runner.run_population(population)
    restarted = SQLAlchemyExperimentRepository(sessions)
    record = await restarted.get(spec.experiment_id)
    runs = await restarted.list_runs(spec.experiment_id)
    members = await restarted.list_members(spec.experiment_id)
    events = await restarted.list_integrity_events(spec.experiment_id)
    progress = await restarted.list_progress(spec.experiment_id)

    assert record is not None
    assert record.status is ExperimentStatus.COMPLETED
    assert record.result_fingerprint == result.result_fingerprint
    assert len(runs) == 1
    assert runs[0].metrics is not None
    assert len(members) == 1
    assert events[0].event_type.value == "partition_access"
    assert len(progress) == 1
    assert progress[0].state is RunProgressState.COMPLETED
    assert progress[0].latest_checkpoint is not None
    assert progress[0].completed_steps == progress[0].total_steps
    await engine.dispose()
