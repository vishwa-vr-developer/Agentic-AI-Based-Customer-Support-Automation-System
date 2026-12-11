"""One entry point for tests and quality checks (see docs/TESTING.md).

    python scripts/check.py unit            # or integration, api, agents, rag,
                                            #    security, performance, evaluation
    python scripts/check.py frontend        # page tests, then pages against the real API
    python scripts/check.py all             # lint, every backend and frontend test, audit
    python scripts/check.py lint | audit | coverage
    python scripts/check.py live            # real Gemini calls: needs a key, costs quota
    python scripts/check.py load run --users 20 --seconds 30     # see scripts/load_test.py

Anything after the command is passed on to the tool, for example ``unit -x -vv``.
Database tests use TEST_DATABASE_URL and skip, with the reason, if pgvector is missing.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND, FRONTEND = ROOT / "backend", ROOT / "frontend"
FOLDERS = ("unit", "integration", "api", "agents", "rag", "security", "performance", "evaluation")


def run(*args: str, cwd: Path = ROOT) -> int:
    print(f"\n$ [{cwd.relative_to(ROOT).as_posix()}] python -m {' '.join(args)}", flush=True)
    return subprocess.run([sys.executable, "-m", *args], cwd=cwd).returncode


def pytest(*args: str, cwd: Path = BACKEND) -> int:
    return run("pytest", *args, cwd=cwd)


def lint(*extra: str) -> int:
    return run("ruff", "check", ".", *extra)


# Known vulnerabilities that have no fixed release yet. They are skipped, not fixed.
# orjson 3.13.0 (used by LangGraph), published 2026-12-08 to 2026-12-10: remove these
# and update backend/constraints.txt as soon as a newer orjson is released.
AUDIT_IGNORED = ("PYSEC-2026-4403", "PYSEC-2026-4404", "PYSEC-2026-4405", "PYSEC-2026-4406")


def audit(*extra: str) -> int:
    """Static security scan of our code, then known vulnerabilities in installed packages.

    Bandit's gate is medium severity and above; one reviewed finding in an old migration
    (internal constants in SQL) is excluded. pip-audit sends package names and versions to
    the public vulnerability service.
    """
    scan = run("bandit", "-q", "-ll", "-r", "backend/app", "backend/alembic", "scripts", "frontend",
               "-x", "frontend/tests,backend/alembic/versions/b5a1c9d2e7f3_knowledge_document_metadata.py")
    ignored = [arg for vuln in AUDIT_IGNORED for arg in ("--ignore-vuln", vuln)]
    return scan | run("pip_audit", "--progress-spinner", "off", *ignored, *extra)


def main(argv: list[str]) -> int:
    command, extra = (argv[0], argv[1:]) if argv else ("", [])
    if command in FOLDERS:
        return pytest(f"tests/{command}", *extra)
    if command == "frontend":
        return pytest(*extra, cwd=FRONTEND) | pytest("tests/frontend", *extra)
    if command == "all":
        results = [lint(), pytest(*extra), pytest(*extra, cwd=FRONTEND), audit()]
        return int(any(results))
    if command == "lint":
        return lint(*extra)
    if command == "audit":
        return audit(*extra)
    if command == "coverage":
        return pytest("--cov=app", "--cov-branch", "--cov-report=term-missing:skip-covered", *extra)
    if command == "live":
        return pytest("--live", "-m", "live", "-rs", *extra)
    if command == "load":
        return subprocess.run([sys.executable, str(ROOT / "scripts" / "load_test.py"), *extra]).returncode
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
