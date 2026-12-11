"""Create the secret files Docker Compose mounts. Existing files are never changed.

    python scripts/init_secrets.py [directory]     # default: secrets/

Random values are written for the two database passwords and the signing key. The Gemini
key file is left empty: paste your key into it. Values are never printed.

The directory is limited to its owner; the files stay readable because containers run as
other users and read them through the mount.
"""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = {"postgres_password": 24, "app_db_password": 24, "secret_key": 48, "gemini_api_key": 0}


def create(directory: Path) -> list[str]:
    directory.mkdir(parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    created = []
    for name, size in FILES.items():
        try:
            with open(directory / name, "x", encoding="utf-8", newline="") as handle:
                handle.write(secrets.token_urlsafe(size) if size else "")
        except FileExistsError:
            continue
        os.chmod(directory / name, 0o644)
        created.append(name)
    return created


def main() -> int:
    directory = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "secrets"
    created = create(directory)
    print(f"Created in {directory}: {', '.join(created) or 'nothing (all files exist)'}")
    key = directory / "gemini_api_key"
    if not key.read_text(encoding="utf-8").strip():
        print(f"{key} is empty: chat and document upload need a Gemini API key.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
