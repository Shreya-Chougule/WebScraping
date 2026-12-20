"""Create a private, application-schema-only Supabase PostgreSQL backup.

The project ref is pinned. Credentials are loaded from the repository-root
.env and passed only through libpq's child-process environment. The script
does not print connection details or application rows. The custom archive is
validated by listing its table of contents and streaming the full restore
output to Windows NUL (no restore is performed against a live database).
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timezone
from urllib.parse import unquote, urlsplit

from dotenv import dotenv_values


PROJECT_REF = "kpfdhmmocieeejruffuy"
ROOT = Path(__file__).resolve().parents[2]
PG_BIN = Path(r"C:\Program Files\PostgreSQL\17\bin")
PG_DUMP = PG_BIN / "pg_dump.exe"
PG_RESTORE = PG_BIN / "pg_restore.exe"


def _pg_env(database_url: str) -> dict[str, str]:
    parsed = urlsplit(database_url)
    user = unquote(parsed.username or "")
    if (
        parsed.scheme not in {"postgres", "postgresql"}
        or not parsed.hostname
        or not user
        or not parsed.password
        or PROJECT_REF not in parsed.hostname.lower() and PROJECT_REF not in user
        or parsed.path.strip("/") != "postgres"
    ):
        raise ValueError("TARGET_IDENTITY_MISMATCH")
    child = os.environ.copy()
    child.update({
        "PGHOST": parsed.hostname,
        "PGPORT": str(parsed.port or 5432),
        "PGDATABASE": unquote(parsed.path.lstrip("/")),
        "PGUSER": user,
        "PGPASSWORD": unquote(parsed.password),
        "PGSSLMODE": "require",
        "PGCONNECT_TIMEOUT": "8",
    })
    return child


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest().upper()


def main() -> int:
    if not PG_DUMP.is_file() or not PG_RESTORE.is_file():
        print("APPLICATION_BACKUP=UNAVAILABLE_POSTGRESQL_17_TOOLS_MISSING")
        return 2
    values = dotenv_values(ROOT / ".env")
    supabase_url = values.get("SUPABASE_URL")
    database_url = values.get("DATABASE_URL")
    if not isinstance(supabase_url, str) or not isinstance(database_url, str):
        print("APPLICATION_BACKUP=UNAVAILABLE_REQUIRED_CONFIGURATION_MISSING")
        return 2
    api = urlsplit(supabase_url)
    if api.scheme != "https" or api.hostname != f"{PROJECT_REF}.supabase.co":
        print("APPLICATION_BACKUP=STOPPED_SUPABASE_URL_IDENTITY_MISMATCH")
        return 3
    try:
        child_env = _pg_env(database_url)
    except ValueError:
        print("APPLICATION_BACKUP=STOPPED_DATABASE_TARGET_IDENTITY_MISMATCH")
        return 3

    backup_dir = Path(os.environ["LOCALAPPDATA"]) / "ScrapeScout" / "Backups" / "Task4"
    backup_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archive = backup_dir / f"scrapescout-public-schema-{timestamp}.dump"
    manifest = archive.with_suffix(".manifest.json")

    dump = subprocess.run(
        [
            str(PG_DUMP), "--format=custom", "--compress=6", "--schema=public",
            "--no-owner", "--no-privileges", "--file", str(archive),
        ],
        cwd=ROOT,
        env=child_env,
        capture_output=True,
        text=True,
        timeout=1800,
        check=False,
    )
    if dump.returncode != 0 or not archive.is_file() or archive.stat().st_size == 0:
        print("APPLICATION_BACKUP=FAILED_PGDUMP_DETAILS_SUPPRESSED")
        return 4

    toc = subprocess.run(
        [str(PG_RESTORE), "--list", str(archive)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if toc.returncode != 0:
        print("APPLICATION_BACKUP=FAILED_ARCHIVE_INDEX_VALIDATION")
        return 5
    toc_entries = sum(
        bool(line.strip()) and not line.lstrip().startswith(";")
        for line in toc.stdout.splitlines()
    )
    if toc_entries < 1:
        print("APPLICATION_BACKUP=FAILED_EMPTY_ARCHIVE_INDEX")
        return 5

    # Force decompression/decoding of all selected archive entries without
    # restoring real application data onto any database.
    stream_check = subprocess.run(
        [str(PG_RESTORE), "--schema=public", "--file", "NUL", str(archive)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=1800,
        check=False,
    )
    if stream_check.returncode != 0:
        print("APPLICATION_BACKUP=FAILED_FULL_STREAM_VALIDATION_DETAILS_SUPPRESSED")
        return 6

    record = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "project_ref": PROJECT_REF,
        "backup_scope": "public application schema only",
        "format": "PostgreSQL custom archive",
        "includes_auth_storage_platform_schemas": False,
        "archive_file": archive.name,
        "archive_bytes": archive.stat().st_size,
        "toc_entries": toc_entries,
        "sha256": _sha256(archive),
        "validation": "pg_restore --list and full public-schema stream-to-NUL passed",
    }
    manifest.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print("APPLICATION_BACKUP=PASS")
    print(f"BACKUP_PATH={archive}")
    print(f"MANIFEST_PATH={manifest}")
    print(f"BACKUP_BYTES={record['archive_bytes']}")
    print(f"ARCHIVE_TOC_ENTRIES={toc_entries}")
    print(f"BACKUP_SHA256={record['sha256']}")
    print("ARCHIVE_INDEX_VALIDATION=PASS")
    print("FULL_ARCHIVE_STREAM_VALIDATION=PASS")
    print("DATABASE_MODIFIED=NO")
    print("HOSTED_MIGRATION_EXECUTED=NO")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.TimeoutExpired:
        print("APPLICATION_BACKUP=FAILED_TIMEOUT_DETAILS_SUPPRESSED")
        raise SystemExit(7)
