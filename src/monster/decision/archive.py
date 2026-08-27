from __future__ import annotations

import gzip
import hashlib
import os
from collections.abc import Iterator
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from monster.decision.audit import DecisionHistoryItem, canonical_json_bytes
from monster.decision.models import DecisionAuditRecord
from monster.decision.repository import DecisionRepository
from monster.experiment.models import ExperimentStatus, RunStatus
from monster.experiment.repository import ExperimentRepository


ARCHIVE_SCHEMA_VERSION = "decision-audit-archive-v1"


class DecisionArchiveManifest(BaseModel):
    model_config = ConfigDict(frozen=True)

    archive_schema_version: str = ARCHIVE_SCHEMA_VERSION
    experiment_id: str
    experiment_result_fingerprint: str = Field(min_length=64, max_length=64)
    record_count: int = Field(ge=0)
    run_count: int = Field(ge=0)
    uncompressed_bytes: int = Field(ge=0)
    compressed_bytes: int = Field(ge=0)
    records_fingerprint: str = Field(min_length=64, max_length=64)
    archive_sha256: str = Field(min_length=64, max_length=64)


class ArchiveVerification(BaseModel):
    model_config = ConfigDict(frozen=True)

    valid: bool
    manifest: DecisionArchiveManifest
    sampled_decision_ids: tuple[str, ...]


class ArchivedDecisionEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    archive_schema_version: str = ARCHIVE_SCHEMA_VERSION
    experiment_id: str
    experiment_result_fingerprint: str
    run_id: str
    member_id: str
    account_id: str
    decision: DecisionAuditRecord
    history: DecisionHistoryItem


class DecisionAuditArchiveService:
    def __init__(
        self,
        experiments: ExperimentRepository,
        decisions: DecisionRepository,
    ) -> None:
        self._experiments = experiments
        self._decisions = decisions

    async def create(
        self, experiment_id: str, archive_path: Path
    ) -> DecisionArchiveManifest:
        record = await self._experiments.get(experiment_id)
        if record is None:
            raise ValueError("experiment not found")
        if record.status is not ExperimentStatus.COMPLETED:
            raise ValueError("only COMPLETED experiments can be archived")
        if record.result_fingerprint is None:
            raise ValueError("completed experiment has no result fingerprint")
        runs = await self._experiments.list_runs(experiment_id)
        if any(run.status not in {RunStatus.COMPLETED, RunStatus.DISQUALIFIED} for run in runs):
            raise ValueError("experiment contains an active run")
        archived_runs = [run for run in runs if run.replay_session_id is not None]
        archive_path = archive_path.resolve()
        manifest_path = self.manifest_path(archive_path)
        if archive_path.exists() or manifest_path.exists():
            raise FileExistsError("immutable decision archive already exists")
        archive_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = archive_path.with_name(f".{archive_path.name}.tmp")
        temporary_manifest = manifest_path.with_name(f".{manifest_path.name}.tmp")
        record_digest = hashlib.sha256()
        record_count = 0
        uncompressed_bytes = 0
        try:
            with temporary.open("xb") as raw_file:
                with gzip.GzipFile(
                    filename="", mode="wb", fileobj=raw_file, compresslevel=6, mtime=0
                ) as compressed:
                    for run in archived_runs:
                        history_iterator = self._decisions.iter_history(
                            run.replay_session_id
                        ).__aiter__()
                        async for decision in self._decisions.iter_decisions(
                            run.replay_session_id
                        ):
                            history = await anext(history_iterator)
                            if history.decision_id != decision.decision.decision_id:
                                raise ValueError("decision history ordering mismatch")
                            line = canonical_json_bytes(
                                ArchivedDecisionEntry(
                                    experiment_id=experiment_id,
                                    experiment_result_fingerprint=record.result_fingerprint,
                                    run_id=run.run_id,
                                    member_id=run.monster_id,
                                    account_id=run.replay_session_id,
                                    decision=decision,
                                    history=history,
                                )
                            ) + b"\n"
                            compressed.write(line)
                            record_digest.update(line)
                            record_count += 1
                            uncompressed_bytes += len(line)
                raw_file.flush()
                os.fsync(raw_file.fileno())
            archive_bytes = temporary.read_bytes()
            manifest = DecisionArchiveManifest(
                experiment_id=experiment_id,
                experiment_result_fingerprint=record.result_fingerprint,
                record_count=record_count,
                run_count=len(archived_runs),
                uncompressed_bytes=uncompressed_bytes,
                compressed_bytes=len(archive_bytes),
                records_fingerprint=record_digest.hexdigest(),
                archive_sha256=hashlib.sha256(archive_bytes).hexdigest(),
            )
            os.replace(temporary, archive_path)
            with temporary_manifest.open("xb") as target:
                target.write(canonical_json_bytes(manifest) + b"\n")
                target.flush()
                os.fsync(target.fileno())
            os.replace(temporary_manifest, manifest_path)
            return manifest
        finally:
            if temporary.exists():
                temporary.unlink()
            if temporary_manifest.exists():
                temporary_manifest.unlink()

    @staticmethod
    def manifest_path(archive_path: Path) -> Path:
        return archive_path.with_name(f"{archive_path.name}.manifest.json")

    @classmethod
    def verify(cls, archive_path: Path) -> ArchiveVerification:
        archive_path = archive_path.resolve()
        manifest = DecisionArchiveManifest.model_validate_json(
            cls.manifest_path(archive_path).read_text(encoding="utf-8")
        )
        archive_bytes = archive_path.read_bytes()
        if len(archive_bytes) != manifest.compressed_bytes:
            raise ValueError("decision archive compressed size mismatch")
        if hashlib.sha256(archive_bytes).hexdigest() != manifest.archive_sha256:
            raise ValueError("decision archive checksum mismatch")
        digest = hashlib.sha256()
        count = uncompressed = 0
        sampled: list[tuple[str, str]] = []
        run_ids: set[str] = set()
        with gzip.open(archive_path, "rb") as source:
            for raw_line in source:
                digest.update(raw_line)
                uncompressed += len(raw_line)
                value = ArchivedDecisionEntry.model_validate_json(raw_line)
                if value.archive_schema_version != ARCHIVE_SCHEMA_VERSION:
                    raise ValueError("decision archive record version mismatch")
                if value.experiment_id != manifest.experiment_id:
                    raise ValueError("decision archive experiment mismatch")
                if (
                    value.experiment_result_fingerprint
                    != manifest.experiment_result_fingerprint
                ):
                    raise ValueError("decision archive result fingerprint mismatch")
                decision = value.decision
                run_ids.add(value.run_id)
                if decision.account_id != value.account_id:
                    raise ValueError("decision archive account linkage mismatch")
                if value.history.decision_id != decision.decision.decision_id:
                    raise ValueError("decision archive lifecycle mismatch")
                if (
                    decision.paper_transaction_id is not None
                    and decision.risk_decision_id is None
                ):
                    raise ValueError("archived execution has no RiskDecision linkage")
                decision_id = decision.decision.decision_id
                sampled.append((hashlib.sha256(decision_id.encode()).hexdigest(), decision_id))
                sampled = sorted(sampled)[:3]
                count += 1
        if count != manifest.record_count:
            raise ValueError("decision archive row count mismatch")
        if uncompressed != manifest.uncompressed_bytes:
            raise ValueError("decision archive uncompressed size mismatch")
        if digest.hexdigest() != manifest.records_fingerprint:
            raise ValueError("decision archive records fingerprint mismatch")
        if len(run_ids) != manifest.run_count:
            raise ValueError("decision archive run count mismatch")
        return ArchiveVerification(
            valid=True,
            manifest=manifest,
            sampled_decision_ids=tuple(decision_id for _hash, decision_id in sampled),
        )

    @staticmethod
    def read(archive_path: Path) -> Iterator[DecisionAuditRecord]:
        for entry in DecisionAuditArchiveService.read_entries(archive_path):
            yield entry.decision

    @staticmethod
    def read_entries(archive_path: Path) -> Iterator[ArchivedDecisionEntry]:
        DecisionAuditArchiveService.verify(archive_path)
        with gzip.open(archive_path, "rb") as source:
            for raw_line in source:
                yield ArchivedDecisionEntry.model_validate_json(raw_line)
