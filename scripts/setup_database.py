"""One-time local PostgreSQL provisioning for the project.

Creates (idempotently):
  * a least-privilege login role (NOT a superuser, cannot create roles or databases)
  * the development database and the isolated test database, both owned by that role
  * the pgvector extension in both databases (needs a superuser, which is why this
    script uses an admin connection and the application role does not)

It then writes DATABASE_URL / TEST_DATABASE_URL into the git-ignored ``.env`` file
with a freshly generated random password. Existing non-empty values are preserved.

Admin credentials are read from the environment (PG_ADMIN_PASSWORD) or prompted for;
they are never written to disk or logged.

Usage (from the repository root):
    python scripts/setup_database.py [--host localhost] [--port 5432] [--admin-user postgres]
"""

from __future__ import annotations

import argparse
import getpass
import os
import re
import secrets
import sys
from pathlib import Path

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"
ENV_EXAMPLE = ROOT / ".env.example"

APP_ROLE = "agentic_app"
DEV_DB = "agentic_customer_support"
TEST_DB = "agentic_customer_support_test"


def read_env_value(text: str, key: str) -> str:
    match = re.search(rf"^{re.escape(key)}=(.*)$", text, flags=re.MULTILINE)
    return match.group(1).strip() if match else ""


def set_env_value(text: str, key: str, value: str) -> str:
    line = f"{key}={value}"
    if re.search(rf"^{re.escape(key)}=.*$", text, flags=re.MULTILINE):
        return re.sub(rf"^{re.escape(key)}=.*$", lambda _: line, text, flags=re.MULTILINE)
    return text.rstrip("\n") + f"\n{line}\n"


def connect(host: str, port: int, user: str, password: str, dbname: str) -> psycopg.Connection:
    return psycopg.connect(
        host=host, port=port, user=user, password=password, dbname=dbname,
        connect_timeout=10, autocommit=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=5432)
    parser.add_argument("--admin-user", default="postgres")
    args = parser.parse_args()

    admin_password = os.environ.get("PG_ADMIN_PASSWORD") or getpass.getpass(
        f"Password for PostgreSQL admin user '{args.admin_user}': "
    )

    env_text = (
        ENV_FILE.read_text(encoding="utf-8")
        if ENV_FILE.exists()
        else ENV_EXAMPLE.read_text(encoding="utf-8")
    )
    have_urls = bool(read_env_value(env_text, "DATABASE_URL")) and bool(
        read_env_value(env_text, "TEST_DATABASE_URL")
    )
    app_password = secrets.token_urlsafe(24)  # URL-safe: no characters needing escaping

    try:
        admin = connect(args.host, args.port, args.admin_user, admin_password, "postgres")
    except psycopg.OperationalError as exc:
        print(f"ERROR: cannot connect as admin: {str(exc).splitlines()[0]}", file=sys.stderr)
        return 1

    with admin:
        role_exists = admin.execute(
            "SELECT 1 FROM pg_roles WHERE rolname = %s", (APP_ROLE,)
        ).fetchone()
        password_set = True
        if not role_exists:
            admin.execute(
                sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD {}").format(
                    sql.Identifier(APP_ROLE), sql.Literal(app_password)
                )
            )
            print(f"created role {APP_ROLE}")
        elif not have_urls:
            # Role exists but we do not know its password: rotate it and record it in .env.
            admin.execute(
                sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(APP_ROLE), sql.Literal(app_password))
            )
            print(f"reset password of existing role {APP_ROLE}")
        else:
            password_set = False
            print(f"role {APP_ROLE} exists; keeping the password already recorded in .env")

        for db in (DEV_DB, TEST_DB):
            exists = admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db,)).fetchone()
            if not exists:
                admin.execute(
                    sql.SQL("CREATE DATABASE {} OWNER {}").format(sql.Identifier(db), sql.Identifier(APP_ROLE))
                )
                print(f"created database {db}")
            else:
                print(f"database {db} exists")

        available = admin.execute(
            "SELECT default_version FROM pg_available_extensions WHERE name = 'vector'"
        ).fetchone()

    pgvector_ok = True
    if available is None:
        pgvector_ok = False
        print(
            "WARNING: the pgvector extension is NOT installed on this PostgreSQL server.\n"
            "         Install it (see docs/DATABASE_ARCHITECTURE.md, 'pgvector setup') and re-run this script.",
            file=sys.stderr,
        )
    else:
        for db in (DEV_DB, TEST_DB):
            with connect(args.host, args.port, args.admin_user, admin_password, db) as conn:
                conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
                version = conn.execute("SELECT extversion FROM pg_extension WHERE extname='vector'").fetchone()[0]
                print(f"pgvector {version} enabled in {db}")

    if password_set:  # the new password must be recorded, overwriting any stale URLs
        for key, db in (("DATABASE_URL", DEV_DB), ("TEST_DATABASE_URL", TEST_DB)):
            url = f"postgresql+psycopg://{APP_ROLE}:{app_password}@{args.host}:{args.port}/{db}"
            env_text = set_env_value(env_text, key, url)
        ENV_FILE.write_text(env_text, encoding="utf-8")
        print(f"wrote database URLs to {ENV_FILE.name} (git-ignored)")

    return 0 if pgvector_ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
