"""Create the LangGraph checkpoint schema and tables in the development database (idempotent).

Usage (from the repository root):
    python scripts/setup_checkpointer.py
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.core.exceptions import AppError  # noqa: E402
from app.workflows.checkpointing import open_postgres_checkpointer  # noqa: E402


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        checkpointer = open_postgres_checkpointer()
    except AppError as exc:
        print(f"Checkpoint setup failed: {exc}", file=sys.stderr)
        return 1
    checkpointer.close()
    print("Checkpoint storage is ready.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
