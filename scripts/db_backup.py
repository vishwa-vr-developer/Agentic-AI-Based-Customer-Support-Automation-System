"""Back up, verify and restore the PostgreSQL database. Standard library only.

One backup holds everything: application tables, document embeddings, conversation
history, audit logs and the LangGraph checkpoints.

    python scripts/db_backup.py --compose backup
    python scripts/db_backup.py --compose verify  backups/support-<time>.dump
    python scripts/db_backup.py --compose restore backups/support-<time>.dump --database support_restored

``--compose`` runs the PostgreSQL tools inside the ``db`` container. Without it the local
tools are used, with the usual PGHOST, PGPORT, PGUSER and PGPASSWORD (or .pgpass).
``verify`` and ``restore`` need a superuser (the vector extension requires one).

Safety: ``verify`` restores into a new temporary database and drops only that one.
``restore`` writes only to a database that does not exist or has no tables.

Full procedure: docs/DATABASE_BACKUP_RESTORE.md
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
STAMP = "%Y%m%dT%H%M%SZ"
END = "--end--"
COUNTS_SQL = r"""
SELECT format('SELECT %L || ''|'' || count(*) FROM %I.%I;',
              schemaname || '.' || tablename, schemaname, tablename)
  FROM pg_tables WHERE schemaname IN ('public', 'langgraph') ORDER BY schemaname, tablename \gexec
"""


class BackupError(Exception):
    pass


def env_file_value(path: Path | None, name: str) -> str | None:
    if path and path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == name and value.strip():
                return value.strip()
    return None


class Postgres:
    """Runs psql, pg_dump and pg_restore, here or in the Compose ``db`` service."""

    def __init__(self, compose: bool, env_file: Path | None) -> None:
        self.prefix: list[str] = []
        self.user: list[str] = []
        if compose:
            self.prefix = ["docker", "compose"]
            if env_file and env_file.exists():
                self.prefix += ["--env-file", str(env_file)]
            self.prefix += ["exec", "-T", "db"]
            self.user = ["-U", "postgres"]
        self.compose = compose
        self.bin = os.environ.get("PG_BIN", "")

    def command(self, tool: str, *args: str) -> list[str]:
        program = tool if self.compose or not self.bin else str(Path(self.bin) / tool)
        return [*self.prefix, program, *self.user, *args]

    def run(self, tool: str, *args: str, stdin=None, stdout=subprocess.PIPE, text: str | None = None) -> str:
        # Never inherit stdin: `compose exec` would swallow whatever the caller is reading.
        feed = {"input": text.encode()} if text is not None else {"stdin": stdin or subprocess.DEVNULL}
        result = subprocess.run(self.command(tool, *args), stdout=stdout, stderr=subprocess.PIPE,
                                cwd=ROOT, check=False, **feed)
        if result.returncode != 0:
            message = result.stderr.decode("utf-8", "replace").strip()[-1500:]
            raise BackupError(f"{tool} failed: {message}")
        return result.stdout.decode("utf-8", "replace") if result.stdout else ""

    def sql(self, database: str, statement: str, **variables: str) -> str:
        """Values are passed as psql variables (:'value', :"identifier"), never pasted into SQL."""
        options = [part for name, value in variables.items() for part in ("-v", f"{name}={value}")]
        return self.run("psql", "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1", *options, "-d", database,
                        text=statement).strip()

    def counts(self, database: str) -> dict[str, int]:
        with self.session(database) as ask:
            return parse_counts(ask(COUNTS_SQL))

    @contextlib.contextmanager
    def session(self, database: str):
        """One psql connection kept open, so several statements see one snapshot."""
        process = subprocess.Popen(
            self.command("psql", "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-d", database),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8", cwd=ROOT,
        )

        def ask(statements: str) -> list[str]:
            process.stdin.write(f"{statements}\n\\echo {END}\n")
            process.stdin.flush()
            lines = []
            while True:
                line = process.stdout.readline()
                if not line:
                    raise BackupError("the database connection ended unexpectedly")
                if line.strip() == END:
                    return lines
                if line.strip():
                    lines.append(line.strip())

        try:
            yield ask
        finally:
            with contextlib.suppress(OSError):
                process.stdin.close()
            process.wait(timeout=30)


def parse_counts(lines: list[str]) -> dict[str, int]:
    return {name: int(number) for name, number in (line.rsplit("|", 1) for line in lines)}


def digest(path: Path) -> str:
    checksum = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            checksum.update(block)
    return checksum.hexdigest()


def manifest_path(dump: Path) -> Path:
    return dump.with_suffix(".json")


def read_manifest(dump: Path) -> dict:
    if not dump.is_file() or not manifest_path(dump).is_file():
        raise BackupError("the backup file or its .json manifest is missing")
    manifest = json.loads(manifest_path(dump).read_text(encoding="utf-8"))
    if digest(dump) != manifest["sha256"]:
        raise BackupError("checksum mismatch: the backup file is damaged or was changed")
    return manifest


def backup(postgres: Postgres, database: str, directory: Path, uploads: Path | None = None) -> Path:
    os.umask(0o077)  # backups hold personal data: owner only
    directory.mkdir(parents=True, exist_ok=True)
    taken = datetime.now(UTC)
    dump = directory / f"{database}-{taken.strftime(STAMP)}.dump"
    part = dump.with_suffix(".part")
    try:
        with postgres.session(database) as ask:
            # The counts and the dump read the same snapshot, so they can be compared exactly.
            snapshot = ask("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\n"
                           "SELECT pg_export_snapshot();")[-1]
            counts = parse_counts(ask(COUNTS_SQL))
            revision = (ask("SELECT version_num FROM public.alembic_version;")
                        if "public.alembic_version" in counts else [])
            with part.open("wb") as handle:
                postgres.run("pg_dump", "-Fc", "--snapshot", snapshot, "-d", database, stdout=handle)
        part.replace(dump)
    finally:
        part.unlink(missing_ok=True)
    manifest = {"database": database, "taken_at": taken.isoformat(timespec="seconds"),
                "alembic_revision": revision[0] if revision else None,
                "sha256": digest(dump), "bytes": dump.stat().st_size, "row_counts": counts}
    if uploads:
        manifest["uploads_archive"] = uploads.name
    manifest_path(dump).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return dump


def backup_uploads(env_file: Path | None, directory: Path, database: str) -> Path | None:
    """The original uploaded documents (their text and embeddings are already in the dump)."""
    command = ["docker", "compose"]
    if env_file and env_file.exists():
        command += ["--env-file", str(env_file)]
    command += ["exec", "-T", "backend", "tar", "-C", "/app/knowledge_base", "-cf", "-", "uploads"]
    os.umask(0o077)
    directory.mkdir(parents=True, exist_ok=True)
    archive = directory / f"{database}-{datetime.now(UTC).strftime(STAMP)}.uploads.tar"
    with archive.open("wb") as handle:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.PIPE,
                                cwd=ROOT, check=False)
    if result.returncode != 0:
        archive.unlink()
        print("Warning: uploaded files were not archived (is the backend running?)", file=sys.stderr)
        return None
    return archive


def prune(directory: Path, database: str, keep_days: int, now: datetime | None = None) -> list[str]:
    """Delete this database's old backups. The newest one is always kept."""
    pattern = re.compile(rf"^{re.escape(database)}-(\d{{8}}T\d{{6}}Z)\.(dump|json|uploads\.tar)$")
    found = []
    for path in directory.iterdir():
        match = pattern.match(path.name)
        if match:
            found.append((datetime.strptime(match[1], STAMP).replace(tzinfo=UTC), path))
    newest = max((when for when, path in found if path.suffix == ".dump"), default=None)
    limit = (now or datetime.now(UTC)) - timedelta(days=keep_days)
    removed = []
    for when, path in found:
        if newest and when < limit and when < newest:
            path.unlink()
            removed.append(path.name)
    return sorted(removed)


def database_exists(postgres: Postgres, name: str) -> bool:
    return postgres.sql("postgres", "SELECT 1 FROM pg_database WHERE datname = :'name'", name=name) == "1"


def table_count(postgres: Postgres, name: str) -> int:
    return int(postgres.sql(name, "SELECT count(*) FROM pg_tables "
                                  "WHERE schemaname NOT IN ('pg_catalog', 'information_schema')"))


def restore_into(postgres: Postgres, dump: Path, name: str, owner: str | None) -> None:
    if not NAME.match(name) or (owner and not NAME.match(owner)):
        raise BackupError("database and role names may use letters, digits and underscores only")
    if not database_exists(postgres, name):
        postgres.sql("postgres", 'CREATE DATABASE :"name"', name=name)
    elif table_count(postgres, name):
        raise BackupError(f"database '{name}' already has tables. Nothing was changed. "
                          "Restore into a new database name.")
    if owner:
        postgres.sql("postgres", 'ALTER DATABASE :"name" OWNER TO :"owner"', name=name, owner=owner)
        postgres.sql("postgres", 'REVOKE ALL ON DATABASE :"name" FROM PUBLIC', name=name)
    with dump.open("rb") as handle:
        # All or nothing. Table ownership comes from the dump, so its role must exist.
        postgres.run("pg_restore", "--single-transaction", "-d", name, stdin=handle)


def compare(postgres: Postgres, name: str, manifest: dict) -> list[str]:
    expected, found = manifest["row_counts"], postgres.counts(name)
    return [f"{table}: expected {expected.get(table)}, found {found.get(table)}"
            for table in sorted(expected.keys() | found.keys()) if expected.get(table) != found.get(table)]


def verify(postgres: Postgres, dump: Path) -> dict:
    """Prove a backup can be restored, using a temporary database."""
    manifest = read_manifest(dump)
    name = f"restore_check_{secrets.token_hex(6)}"
    try:
        restore_into(postgres, dump, name, None)
        differences = compare(postgres, name, manifest)
        embeddings = (postgres.sql(name, "SELECT count(embedding) FROM public.document_chunks")
                      if "public.document_chunks" in manifest["row_counts"] else "0")
    finally:
        if database_exists(postgres, name):
            postgres.sql("postgres", 'DROP DATABASE :"name"', name=name)  # only the one created above
    if differences:
        raise BackupError("restored data differs: " + "; ".join(differences))
    return {"tables": len(manifest["row_counts"]), "rows": sum(manifest["row_counts"].values()),
            "embeddings": int(embeddings)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--compose", action="store_true", help="use the db container")
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env.production")
    commands = parser.add_subparsers(dest="command", required=True)
    take = commands.add_parser("backup")
    take.add_argument("--database")
    take.add_argument("--directory", type=Path)
    take.add_argument("--keep-days", type=int)
    commands.add_parser("verify").add_argument("file", type=Path)
    back = commands.add_parser("restore")
    back.add_argument("file", type=Path)
    back.add_argument("--database", required=True, help="a new (or empty) database")
    back.add_argument("--owner", help="role that will own it (default: STACK_DB_USER with --compose)")
    args = parser.parse_args()

    env_file = args.env_file
    setting = lambda name: os.environ.get(name) or env_file_value(env_file, name)  # noqa: E731
    postgres = Postgres(args.compose, env_file)
    try:
        if args.command == "backup":
            database = (args.database or (setting("STACK_DB_NAME") or "support" if args.compose
                                          else setting("DB_NAME") or os.environ.get("PGDATABASE")))
            if not database or not NAME.match(database):
                raise BackupError("give --database (or set DB_NAME)")
            directory = args.directory or Path(setting("BACKUP_DIR") or ROOT / "backups")
            keep = args.keep_days if args.keep_days is not None else int(setting("BACKUP_KEEP_DAYS") or 14)
            uploads = backup_uploads(env_file, directory, database) if args.compose else None
            dump = backup(postgres, database, directory, uploads)
            print(f"Backup written: {dump} ({dump.stat().st_size:,} bytes)")
            removed = prune(directory, database, keep) if keep > 0 else []
            if removed:
                print(f"Removed {len(removed)} files older than {keep} days")
        elif args.command == "verify":
            result = verify(postgres, args.file.resolve())
            print(f"Verified: restored {result['tables']} tables, {result['rows']} rows, "
                  f"{result['embeddings']} embeddings; row counts match the backup.")
        else:
            dump = args.file.resolve()
            manifest = read_manifest(dump)
            owner = args.owner or ((setting("STACK_DB_USER") or "support_app") if args.compose else None)
            restore_into(postgres, dump, args.database, owner)
            differences = compare(postgres, args.database, manifest)
            if differences:
                raise BackupError("restored data differs: " + "; ".join(differences))
            print(f"Restored into '{args.database}'; row counts match. "
                  "Point the application at it only after checking it.")
    except (BackupError, OSError, ValueError) as exc:
        print(f"Failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
