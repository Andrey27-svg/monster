import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import local_backup


def make_backup(tmp_path: Path) -> Path:
    dump = tmp_path / "monster_20260811T120000Z.dump"
    dump.write_bytes(b"valid-custom-dump")
    dump.with_suffix(".json").write_text(json.dumps({
        "format": "monster-local-backup-v1",
        "sha256": hashlib.sha256(dump.read_bytes()).hexdigest(),
        "size_bytes": dump.stat().st_size,
        "alembic_head": local_backup.ALEMBIC_HEAD,
        "schema_revision": local_backup.ALEMBIC_HEAD,
        "important_row_counts": {},
    }), encoding="utf-8")
    return dump


def test_backup_verification_checks_checksum_and_archive(monkeypatch, tmp_path: Path) -> None:
    dump = make_backup(tmp_path)
    monkeypatch.setattr(local_backup, "_docker_from_file", lambda *a, **k: SimpleNamespace(
        stdout=b"1; TABLE DATA public alembic_version\n2; TABLE DATA public ohlcv_candles\n"
    ))
    assert local_backup.verify_backup(dump)["valid"] is True
    dump.write_bytes(b"tampered")
    with pytest.raises(local_backup.BackupError, match="checksum"):
        local_backup.verify_backup(dump)


def test_retention_is_bounded(tmp_path: Path) -> None:
    for index in range(5):
        path = tmp_path / f"monster_{index}.dump"
        path.write_bytes(str(index).encode())
        path.with_suffix(".json").write_text("{}")
    local_backup._apply_retention(tmp_path, retention=3)
    assert len(list(tmp_path.glob("*.dump"))) == 3
    assert len(list(tmp_path.glob("*.json"))) == 3
