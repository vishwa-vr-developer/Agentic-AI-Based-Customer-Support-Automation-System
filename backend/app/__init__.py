"""Backend application package."""

import os
from pathlib import Path

__version__ = "0.7.0"

# Settings that may be given as ``NAME_FILE`` (a mounted secret) instead of ``NAME``.
SECRET_SETTINGS = ("SECRET_KEY", "GEMINI_API_KEY", "DATABASE_URL", "DB_PASSWORD")


def load_secret_files(environ: dict[str, str] | None = None) -> None:
    """Read ``NAME_FILE`` into ``NAME`` before any settings object is built.

    An explicit ``NAME`` wins. An empty file leaves the setting unset. A file that is
    named but cannot be read stops the program: starting without it would be worse.
    """
    environ = os.environ if environ is None else environ
    for name in SECRET_SETTINGS:
        path = environ.get(f"{name}_FILE")
        if not path or environ.get(name):
            continue
        try:
            value = Path(path).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise RuntimeError(f"{name}_FILE cannot be read ({type(exc).__name__})") from None
        if value:
            environ[name] = value


load_secret_files()
