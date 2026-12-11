"""Insert fictional development data into the development database (idempotent).

Usage (from the repository root):
    python scripts/seed_database.py
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.database.config import get_database_settings  # noqa: E402
from app.database.connection import check_database_health  # noqa: E402
from app.database.seed import seed_database  # noqa: E402
from app.database.session import session_scope  # noqa: E402


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if get_database_settings().app_env.lower() == "production":
        print("Refusing to seed development data in a production environment.", file=sys.stderr)
        return 1

    health = check_database_health()
    if not health.connected:
        print(f"Database not reachable: {'; '.join(health.errors)}", file=sys.stderr)
        return 1

    with session_scope() as session:
        counts = seed_database(session)

    created = {k: v for k, v in counts.items() if v}
    print("Created:", created if created else "nothing (database already seeded)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
