"""Deployment step: bring the database to the current schema. Only ever upgrades.

Waits for the database, runs ``alembic upgrade head``, then creates the LangGraph
checkpoint tables if they are missing. It never downgrades, resets or deletes anything.
Take a backup first (docs/DATABASE_BACKUP_RESTORE.md).

    docker compose run --rm migrate          # in containers
    python scripts/migrate.py                # with DATABASE_URL set
    python scripts/migrate.py --check        # report only; exit 2 if an upgrade is needed
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from alembic.runtime.migration import MigrationContext  # noqa: E402
from alembic.script import ScriptDirectory  # noqa: E402
from sqlalchemy import Engine, text  # noqa: E402
from sqlalchemy.exc import SQLAlchemyError  # noqa: E402

from app.core.exceptions import AppError  # noqa: E402
from app.database.config import resolve_database_url  # noqa: E402
from app.database.connection import create_db_engine, safe_error  # noqa: E402
from app.workflows.checkpointing import open_postgres_checkpointer  # noqa: E402


def wait_for_database(engine: Engine, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while True:
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            return
        except SQLAlchemyError as exc:
            if time.monotonic() >= deadline:
                raise SystemExit(f"Database not reachable: {safe_error(exc)}") from None
            time.sleep(2)


def current_revision(engine: Engine) -> str | None:
    with engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_revision()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="change nothing")
    parser.add_argument("--wait", type=float, default=60, help="seconds to wait for the database")
    args = parser.parse_args()

    try:
        url = resolve_database_url()
    except AppError as exc:
        print(f"Not configured: {exc}", file=sys.stderr)
        return 1
    config = Config(str(BACKEND / "alembic.ini"))
    config.attributes["database_url"] = url
    scripts = ScriptDirectory.from_config(config)
    head = scripts.get_current_head()

    engine = create_db_engine(url, pool_size=1, max_overflow=0)
    try:
        wait_for_database(engine, args.wait)
        before = current_revision(engine)
        print(f"Database revision: {before or 'empty'}; code revision: {head}")
        if before and before not in {script.revision for script in scripts.walk_revisions()}:
            print("The database is newer than this code. Do not downgrade: run the matching "
                  "release, or restore a backup (docs/DATABASE_BACKUP_RESTORE.md).", file=sys.stderr)
            return 1
        if args.check:
            return 0 if before == head else 2
        command.upgrade(config, "head")
        open_postgres_checkpointer(url).close()
        print(f"Database is at revision {current_revision(engine)}; checkpoint storage is ready.")
        return 0
    except (SQLAlchemyError, AppError) as exc:
        reason = safe_error(exc) if isinstance(exc, SQLAlchemyError) else str(exc)
        print(f"Migration failed: {reason}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
