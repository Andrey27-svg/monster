"""Safe local PostgreSQL backup/verification/isolated restore for Monster."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from secrets import token_hex
from typing import Sequence


PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_VERSION = "0.13.0"
ALEMBIC_HEAD = "20260811_0016"
IMPORTANT_TABLES = (
    "alembic_version",
    "paper_accounts",
    "paper_positions",
    "paper_transactions",
    "risk_decisions",
    "decision_audits",
    "ohlcv_candles",
    "runtime_sessions",
    "runtime_recovery_events",
    "market_provenance_ranges",
)


class BackupError(RuntimeError):
    pass


def _docker(*args: str, input_bytes: bytes | None = None, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    command = ["docker", "compose", "-p", "monster", *args]
    result = subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        input=input_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if check and result.returncode != 0:
        raise BackupError(result.stderr.decode("utf-8", errors="replace").strip())
    return result


def _docker_to_file(args: Sequence[str], output_path: Path) -> None:
    command = ["docker", "compose", "-p", "monster", *args]
    with output_path.open("wb") as output:
        result = subprocess.run(
            command, cwd=PROJECT_ROOT, stdout=output, stderr=subprocess.PIPE, check=False
        )
    if result.returncode != 0:
        output_path.unlink(missing_ok=True)
        raise BackupError(result.stderr.decode("utf-8", errors="replace").strip())


def _docker_from_file(args: Sequence[str], input_path: Path) -> subprocess.CompletedProcess[bytes]:
    command = ["docker", "compose", "-p", "monster", *args]
    with input_path.open("rb") as source:
        result = subprocess.run(
            command,
            cwd=PROJECT_ROOT,
            stdin=source,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
    if result.returncode != 0:
        raise BackupError(result.stderr.decode("utf-8", errors="replace").strip())
    return result


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def important_counts(database: str = "monster") -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in IMPORTANT_TABLES:
        result = _docker(
            "exec", "-T", "postgres", "psql", "-U", "monster", "-d", database,
            "-At", "-c", f"SELECT count(*) FROM {table}",
        )
        counts[table] = int(result.stdout.decode().strip())
    return counts


def create_backup(directory: Path, *, retention: int = 3) -> tuple[Path, Path]:
    if not 1 <= retention <= 10:
        raise BackupError("retention must be between 1 and 10")
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    dump_path = directory / f"monster_{stamp}.dump"
    metadata_path = dump_path.with_suffix(".json")
    _docker_to_file(
        ["exec", "-T", "postgres", "pg_dump", "-U", "monster", "-d", "monster", "-Fc"],
        dump_path,
    )
    if dump_path.stat().st_size == 0:
        raise BackupError("pg_dump returned an empty payload")
    metadata = {
        "format": "monster-local-backup-v1",
        "created_at": datetime.now(UTC).isoformat(),
        "database": "monster",
        "project_version": APP_VERSION,
        "alembic_head": ALEMBIC_HEAD,
        "schema_revision": _alembic_revision("monster"),
        "sha256": sha256(dump_path),
        "size_bytes": dump_path.stat().st_size,
        "important_row_counts": important_counts(),
        "docker_compose_project": "monster",
    }
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    _apply_retention(directory, retention=retention)
    return dump_path, metadata_path


def verify_backup(dump_path: Path) -> dict[str, object]:
    dump_path = dump_path.resolve()
    metadata_path = dump_path.with_suffix(".json")
    if not dump_path.is_file() or not metadata_path.is_file():
        raise BackupError("dump or metadata sidecar is missing")
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    if metadata.get("format") != "monster-local-backup-v1":
        raise BackupError("unsupported backup metadata format")
    if metadata.get("sha256") != sha256(dump_path):
        raise BackupError("backup checksum mismatch")
    if metadata.get("size_bytes") != dump_path.stat().st_size:
        raise BackupError("backup size metadata mismatch")
    if metadata.get("alembic_head") != ALEMBIC_HEAD:
        raise BackupError("backup was created for a different Alembic head")
    listing = _docker_from_file(
        ["exec", "-T", "postgres", "pg_restore", "--list"], dump_path
    ).stdout.decode("utf-8", errors="replace")
    if "TABLE DATA" not in listing or "alembic_version" not in listing:
        raise BackupError("pg_restore listing does not contain expected schema/data")
    return {
        "valid": True,
        "sha256": metadata["sha256"],
        "size_bytes": metadata["size_bytes"],
        "schema_revision": metadata["schema_revision"],
        "archive_entries": sum(1 for line in listing.splitlines() if line and not line.startswith(";")),
    }


def restore_smoke(dump_path: Path) -> dict[str, object]:
    verification = verify_backup(dump_path)
    name = f"monster_restore_{datetime.now(UTC).strftime('%Y%m%d%H%M%S')}_{token_hex(3)}"
    if re.fullmatch(r"monster_restore_[0-9]{14}_[0-9a-f]{6}", name) is None:
        raise BackupError("refusing unsafe temporary database name")
    _docker("exec", "-T", "postgres", "createdb", "-U", "monster", name)
    try:
        _docker_from_file(
            [
                "exec", "-T", "postgres", "pg_restore", "-U", "monster", "-d", name,
                "--no-owner", "--no-privileges",
            ],
            dump_path.resolve(),
        )
        restored_revision = _alembic_revision(name)
        metadata = json.loads(dump_path.with_suffix(".json").read_text(encoding="utf-8"))
        restored_counts = important_counts(name)
        if restored_revision != metadata["schema_revision"]:
            raise BackupError("isolated restore Alembic revision mismatch")
        if restored_counts != metadata["important_row_counts"]:
            raise BackupError("isolated restore row counts mismatch")
        return {
            **verification,
            "isolated_restore": "PASS",
            "temporary_database": name,
            "restored_schema_revision": restored_revision,
            "important_row_counts": restored_counts,
        }
    finally:
        # Exact validated temporary name only; active `monster` is never a target.
        _docker("exec", "-T", "postgres", "dropdb", "-U", "monster", "--if-exists", name, check=False)


def _alembic_revision(database: str) -> str:
    result = _docker(
        "exec", "-T", "postgres", "psql", "-U", "monster", "-d", database,
        "-At", "-c", "SELECT version_num FROM alembic_version",
    )
    return result.stdout.decode().strip()


def _apply_retention(directory: Path, *, retention: int) -> None:
    dumps = sorted(directory.glob("monster_*.dump"), key=lambda item: item.stat().st_mtime, reverse=True)
    for old_dump in dumps[retention:]:
        if old_dump.parent.resolve() != directory.resolve():
            raise BackupError("retention target escaped backup directory")
        old_dump.unlink()
        sidecar = old_dump.with_suffix(".json")
        if sidecar.exists():
            sidecar.unlink()


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description=__doc__)
    sub = value.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create")
    create.add_argument("--directory", type=Path, default=PROJECT_ROOT / "backups")
    create.add_argument("--retention", type=int, default=3)
    verify = sub.add_parser("verify")
    verify.add_argument("dump", type=Path)
    restore = sub.add_parser("restore-smoke")
    restore.add_argument("dump", type=Path)
    return value


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "create":
            dump, metadata = create_backup(args.directory, retention=args.retention)
            result = {"created": str(dump), "metadata": str(metadata), **verify_backup(dump)}
        elif args.command == "verify":
            result = verify_backup(args.dump)
        else:
            result = restore_smoke(args.dump)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (BackupError, OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
