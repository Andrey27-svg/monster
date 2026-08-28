from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from contextlib import contextmanager
from uuid import uuid4

from monster.common.fingerprint import canonical_value
from monster.research_trial.models import ResearchTrial, ResearchTrialResult, TrialEvent


class ResearchTrialRepositoryError(RuntimeError):
    pass


class TrialNotFoundError(ResearchTrialRepositoryError):
    pass


class ImmutableArtifactError(ResearchTrialRepositoryError):
    pass


class ConcurrentWriterError(ResearchTrialRepositoryError):
    pass


class FileResearchTrialRepository:
    """Portable research artifacts; no database or financial runtime dependency."""

    def __init__(self, root: Path | str = Path("artifacts/research_trials")) -> None:
        self.root = Path(root)

    def trial_dir(self, trial_id: str) -> Path:
        if (
            not trial_id
            or trial_id in {".", ".."}
            or any(value in trial_id for value in ("/", "\\", ":"))
            or Path(trial_id).name != trial_id
        ):
            raise ValueError("trial_id must be a single safe path component")
        return self.root / trial_id

    @contextmanager
    def writer(self, trial_id: str):
        """Cross-process SINGLE_WRITER guard. A crash leaves a fail-closed lock."""
        directory = self._require(trial_id)
        lock = directory / ".writer.lock"
        try:
            lock.mkdir()
        except FileExistsError as exc:
            raise ConcurrentWriterError(f"trial has another or interrupted writer: {trial_id}") from exc
        try:
            yield
        finally:
            try:
                lock.rmdir()
            except FileNotFoundError:
                pass

    def writer_lock_present(self, trial_id: str) -> bool:
        return (self._require(trial_id) / ".writer.lock").exists()

    def create(self, trial: ResearchTrial, event: TrialEvent) -> None:
        directory = self.trial_dir(trial.trial_id)
        if directory.exists():
            raise ImmutableArtifactError(f"trial already exists: {trial.trial_id}")
        directory.mkdir(parents=True)
        self._write_atomic(directory / "draft.json", trial.model_dump(mode="json"))
        self._append_event(directory / "events.jsonl", event)

    def save_draft(self, trial: ResearchTrial, event: TrialEvent) -> None:
        directory = self._require(trial.trial_id)
        self._write_atomic(directory / "draft.json", trial.model_dump(mode="json"))
        self._append_event(directory / "events.jsonl", event)

    def write_sealed_new(self, trial: ResearchTrial, event: TrialEvent) -> None:
        directory = self._require(trial.trial_id)
        path = directory / "sealed.json"
        if path.exists():
            raise ImmutableArtifactError("sealed manifest already exists")
        self._write_atomic(path, trial.model_dump(mode="json"))
        self._append_event(directory / "events.jsonl", event)

    def write_result_new(self, result: ResearchTrialResult) -> None:
        directory = self._require(result.trial_id)
        path = directory / "result.json"
        if path.exists():
            raise ImmutableArtifactError("result already exists")
        self._write_atomic(path, result.model_dump(mode="json"))

    def append_event(self, trial_id: str, event: TrialEvent) -> None:
        self._append_event(self._require(trial_id) / "events.jsonl", event)

    def read_draft(self, trial_id: str) -> ResearchTrial:
        return self._read_trial(self._require(trial_id) / "draft.json")

    def read_sealed(self, trial_id: str) -> ResearchTrial | None:
        path = self._require(trial_id) / "sealed.json"
        return self._read_trial(path) if path.exists() else None

    def read_result(self, trial_id: str) -> ResearchTrialResult | None:
        path = self._require(trial_id) / "result.json"
        return ResearchTrialResult.model_validate_json(path.read_text(encoding="utf-8")) if path.exists() else None

    def read_events(self, trial_id: str) -> tuple[TrialEvent, ...]:
        path = self._require(trial_id) / "events.jsonl"
        try:
            return tuple(
                TrialEvent.model_validate_json(line)
                for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            )
        except (ValueError, json.JSONDecodeError) as exc:
            raise ResearchTrialRepositoryError("invalid lifecycle event file") from exc

    def list_trial_ids(self) -> tuple[str, ...]:
        if not self.root.exists():
            return ()
        return tuple(sorted(path.name for path in self.root.iterdir() if path.is_dir()))

    def _require(self, trial_id: str) -> Path:
        directory = self.trial_dir(trial_id)
        if not directory.is_dir():
            raise TrialNotFoundError(f"trial not found: {trial_id}")
        return directory

    @staticmethod
    def _read_trial(path: Path) -> ResearchTrial:
        if not path.exists():
            raise TrialNotFoundError(f"trial artifact not found: {path.name}")
        return ResearchTrial.model_validate_json(path.read_text(encoding="utf-8"))

    @staticmethod
    def _append_event(path: Path, event: TrialEvent) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        encoded = json.dumps(canonical_value(event), ensure_ascii=True, sort_keys=True, separators=(",", ":"))
        with path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(encoded + "\n")
            stream.flush()
            os.fsync(stream.fileno())

    @staticmethod
    def _write_atomic(path: Path, payload: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
        try:
            with temporary.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(json.dumps(canonical_value(payload), ensure_ascii=False, sort_keys=True, indent=2) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(path)
            FileResearchTrialRepository._fsync_directory(path.parent)
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _fsync_directory(path: Path) -> None:
        if os.name == "nt":
            return
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
