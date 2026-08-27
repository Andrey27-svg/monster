# Local PostgreSQL backup

OneDrive synchronization is **not** a PostgreSQL backup. The database lives in a
Docker named volume and must be dumped with PostgreSQL tools. Monster uses a
compressed custom-format `pg_dump`, SHA-256 checksum, metadata sidecar and bounded
retention (three backups by default). It never copies live database files.

All examples are Windows PowerShell and use Compose project name `monster`, which
avoids a Cyrillic-path-derived Docker project name.

## Create and verify

```powershell
docker compose -p monster up -d postgres
\.venv\Scripts\python.exe scripts\local_backup.py create --retention 3
\.venv\Scripts\python.exe scripts\local_backup.py verify backups\monster_YYYYMMDDTHHMMSSZ.dump
```

The `.json` sidecar records creation time, project version, expected/current
Alembic revision, size, checksum and important row counts. Verification recomputes
the checksum and asks `pg_restore --list` to parse the archive. A file that merely
exists is not valid.

## Safe isolated restore smoke

```powershell
\.venv\Scripts\python.exe scripts\local_backup.py restore-smoke backups\monster_YYYYMMDDTHHMMSSZ.dump
```

This creates a random `monster_restore_*` database inside local PostgreSQL,
restores the dump, checks Alembic and important row counts, and deletes only that
validated temporary database in `finally`. It never targets active `monster`.

## Real disaster restore

Phase 7.6 does not automate destructive replacement of the active database. Keep
the verified dump/metadata, stop Monster, restore into a separately named
database, verify it, then explicitly change `MONSTER_DATABASE_URL`. Do not restore
over live `monster` without a separate operator-approved procedure.

Backups are opt-in. Retention accepts 1–10 and deletes only older matching
`monster_*.dump`/sidecar pairs inside the selected directory. Keep a verified copy
outside this PC for hardware-loss protection.
