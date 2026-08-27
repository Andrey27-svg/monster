from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import create_async_engine

from monster.decision.adapters import decision_to_thesis
from monster.decision.archive import DecisionAuditArchiveService
from monster.decision.audit import (
    AUDIT_SCHEMA_VERSION,
    DecisionAuditCorrection,
    audit_correction_fingerprint,
)
from monster.decision.policy import BaselineDecisionPolicy
from monster.experiment.fingerprint import fingerprint
from monster.scanner.models import ScanState
from monster.storage.database import Base, create_session_factory
from monster.storage.decision import SQLAlchemyDecisionRepository
from monster.storage.models import (
    DecisionAuditCorrectionRow,
    DecisionAuditOutcomeRow,
    DecisionAuditPayloadRow,
    DecisionAuditRow,
)
from monster.storage.paper import SQLAlchemyPaperRepository
from tests.decision.helpers import NOW, make_context
from tests.experiment.helpers import make_runner


async def _compact_repository():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = create_session_factory(engine)
    for account_id in ("compact-a", "compact-b"):
        paper = SQLAlchemyPaperRepository(sessions, account_id=account_id)
        await paper.ensure_account(Decimal("1000"))
    return engine, sessions, SQLAlchemyDecisionRepository(sessions)


async def test_compact_audit_preserves_semantics_and_deduplicates_payloads() -> None:
    engine, sessions, repository = await _compact_repository()
    decision = BaselineDecisionPolicy().decide(make_context())

    first = await repository.save(
        "compact-a", decision, decision_to_thesis(decision)
    )
    second = await repository.save(
        "compact-b", decision, decision_to_thesis(decision)
    )
    restarted = SQLAlchemyDecisionRepository(sessions)
    loaded = await restarted.get("compact-a", decision.decision_id)

    async with sessions() as session:
        rows = list((await session.scalars(select(DecisionAuditRow))).all())
        payload_counts = dict(
            (
                await session.execute(
                    select(
                        DecisionAuditPayloadRow.payload_type,
                        func.count(DecisionAuditPayloadRow.payload_fingerprint),
                    ).group_by(DecisionAuditPayloadRow.payload_type)
                )
            ).all()
        )

    assert first.record.decision == decision
    assert second.record.decision == decision
    assert loaded == first.record
    assert all(row.audit_schema_version == AUDIT_SCHEMA_VERSION for row in rows)
    assert all(row.decision_payload is None for row in rows)
    assert all(row.context_payload for row in rows)
    assert payload_counts == {"MARKET_INPUT": 1, "POLICY": 1}
    await engine.dispose()


async def test_no_action_and_executable_lifecycle_survive_restart() -> None:
    engine, sessions, repository = await _compact_repository()
    executable = BaselineDecisionPolicy().decide(make_context())
    no_action = BaselineDecisionPolicy().decide(
        make_context(scan_state=ScanState.UNAVAILABLE)
    )
    await repository.save("compact-a", executable, decision_to_thesis(executable))
    await repository.save("compact-a", no_action, decision_to_thesis(no_action))

    completed = await repository.record_outcome(
        "compact-a",
        executable.decision_id,
        risk_decision_id="risk-immutable",
        risk_status="APPROVED",
        approved_notional_rub=Decimal("80"),
        paper_transaction_id="losing-fill",
        position_id="position-immutable",
        execution_status="EXECUTED",
        execution_error=None,
        updated_at=NOW,
    )

    restarted = SQLAlchemyDecisionRepository(sessions)
    restored_no_action = await restarted.get("compact-a", no_action.decision_id)
    restored_executable = await restarted.get("compact-a", executable.decision_id)
    history = [item async for item in restarted.iter_history("compact-a")]

    assert restored_no_action is not None
    assert restored_no_action.decision == no_action
    assert restored_executable == completed
    assert restored_executable.risk_decision_id == "risk-immutable"
    assert restored_executable.paper_transaction_id == "losing-fill"
    assert {item.decision_id for item in history} == {
        executable.decision_id,
        no_action.decision_id,
    }

    with pytest.raises(ValueError, match="RiskDecision"):
        await repository.record_outcome(
            "compact-a",
            no_action.decision_id,
            risk_decision_id=None,
            risk_status=None,
            approved_notional_rub=None,
            paper_transaction_id="forged-fill",
            position_id=None,
            execution_status="EXECUTED",
            execution_error=None,
            updated_at=NOW,
        )
    with pytest.raises(ValueError, match="immutable decision outcome mismatch"):
        await repository.record_outcome(
            "compact-a",
            executable.decision_id,
            risk_decision_id="different-risk",
            risk_status="REJECTED",
            approved_notional_rub=None,
            paper_transaction_id=None,
            position_id=None,
            execution_status="REJECTED",
            execution_error=None,
            updated_at=NOW,
        )
    await engine.dispose()


async def test_correction_is_append_only_and_does_not_replace_decision() -> None:
    engine, sessions, repository = await _compact_repository()
    decision = BaselineDecisionPolicy().decide(make_context())
    original = (
        await repository.save("compact-a", decision, decision_to_thesis(decision))
    ).record
    correction = DecisionAuditCorrection(
        correction_id="correction-1",
        account_id="compact-a",
        decision_id=decision.decision_id,
        reason="external annotation; original remains authoritative",
        payload={"note": "reviewed"},
        created_at=NOW,
        correction_fingerprint=audit_correction_fingerprint(
            correction_id="correction-1",
            account_id="compact-a",
            decision_id=decision.decision_id,
            supersedes_correction_id=None,
            reason="external annotation; original remains authoritative",
            payload={"note": "reviewed"},
            created_at=NOW,
        ),
    )

    assert await repository.append_correction(correction) == correction
    assert await repository.append_correction(correction) == correction
    assert await repository.get("compact-a", decision.decision_id) == original
    async with sessions() as session:
        assert await session.scalar(select(func.count(DecisionAuditCorrectionRow.correction_id))) == 1
        assert await session.scalar(select(func.count(DecisionAuditOutcomeRow.decision_id))) == 0
    await engine.dispose()


async def test_archive_is_deterministic_verified_and_roundtrips(tmp_path) -> None:
    runner, population, experiments, decisions, _ = make_runner()
    result = await runner.run_population(population)
    service = DecisionAuditArchiveService(experiments, decisions)
    first_path = tmp_path / "first.ndjson.gz"
    second_path = tmp_path / "second.ndjson.gz"
    experiment_id = runner.spec.experiment_id

    first = await service.create(experiment_id, first_path)
    second = await service.create(experiment_id, second_path)
    verification = service.verify(first_path)
    archived = list(service.read(first_path))
    hot = []
    for run in await experiments.list_runs(experiment_id):
        if run.replay_session_id is not None:
            hot.extend(await decisions.list_decisions(run.replay_session_id))

    assert first == second
    assert first_path.read_bytes() == second_path.read_bytes()
    assert verification.valid is True
    assert archived == hot
    assert first.record_count == len(hot)

    corrupted = bytearray(first_path.read_bytes())
    corrupted[-1] ^= 1
    first_path.write_bytes(corrupted)
    with pytest.raises(ValueError, match="checksum"):
        service.verify(first_path)


async def test_active_experiment_cannot_be_archived(tmp_path) -> None:
    runner, _, experiments, decisions, _ = make_runner()
    await experiments.create(runner.spec)

    with pytest.raises(ValueError, match="COMPLETED"):
        await DecisionAuditArchiveService(experiments, decisions).create(
            runner.spec.experiment_id, tmp_path / "active.ndjson.gz"
        )


async def test_full_experiment_fingerprint_is_independent_of_audit_storage() -> None:
    legacy_runner, population, _, legacy_decisions, _ = make_runner()
    compact_runner, compact_population, _, _, _ = make_runner()
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = create_session_factory(engine)
    compact_decisions = SQLAlchemyDecisionRepository(sessions)
    compact_runner.decisions = compact_decisions

    legacy = await legacy_runner.run_population(population)
    compact = await compact_runner.run_population(compact_population)
    legacy_run = legacy.member_results["monster-a"][0]
    compact_run = compact.member_results["monster-a"][0]

    assert compact.result_fingerprint == legacy.result_fingerprint
    assert compact_run.decision_sequence_fingerprint == legacy_run.decision_sequence_fingerprint
    assert compact_run.metrics == legacy_run.metrics
    assert compact_run.gate_diagnostics == legacy_run.gate_diagnostics
    assert len(await compact_decisions.list_decisions(compact_run.replay_session_id)) == len(await legacy_decisions.list_decisions(legacy_run.replay_session_id))
    await engine.dispose()


@pytest.mark.parametrize("population_size", (1, 10, 50))
async def test_population_reuses_market_and_policy_payloads(
    population_size: int,
) -> None:
    runner, population, _, _, _ = make_runner(population_size=population_size)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = create_session_factory(engine)
    runner.decisions = SQLAlchemyDecisionRepository(sessions)

    await runner.run_population(population)
    async with sessions() as session:
        decisions = await session.scalar(select(func.count(DecisionAuditRow.decision_id)))
        payload_counts = dict(
            (
                await session.execute(
                    select(
                        DecisionAuditPayloadRow.payload_type,
                        func.count(DecisionAuditPayloadRow.payload_fingerprint),
                    ).group_by(DecisionAuditPayloadRow.payload_type)
                )
            ).all()
        )

    assert decisions == population_size * 6
    assert payload_counts == {"MARKET_INPUT": 6, "POLICY": 1}
    await engine.dispose()
