"""Central logging setup with secret redaction.

Services log metadata only (model, duration, attempts, token counts, error type); they
never log prompts, replies or customer data. The filter below is a second safety net.
"""

from __future__ import annotations

import json
import logging
from contextvars import ContextVar
from datetime import UTC, datetime

from app.core.redaction import redact

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s"
# Set by the API's request middleware; "-" outside a request.
request_id_var: ContextVar[str] = ContextVar("request_id", default="-")


def current_request_id() -> str | None:
    """The id of the HTTP request being handled, for storing next to what it caused."""
    value = request_id_var.get()
    return None if value == "-" else value


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = ()
        record.request_id = request_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line. Fields passed as ``extra={"fields": {...}}`` are merged in."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "request_id": request_id_var.get(),
            "message": record.getMessage(),
            **getattr(record, "fields", {}),
        }
        if record.exc_info:  # the type only: exception messages can carry data
            entry["error_type"] = record.exc_info[0].__name__
        return json.dumps(entry, default=str)


def configure_logging(level: int | str = logging.INFO, *, json_format: bool = False) -> None:
    """Configure the root logger once (call from application entry points, not libraries)."""
    root = logging.getLogger()
    root.setLevel(level)
    if any(getattr(h, "_app_handler", False) for h in root.handlers):
        return
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter() if json_format else logging.Formatter(LOG_FORMAT))
    handler.addFilter(RedactingFilter())
    handler._app_handler = True  # type: ignore[attr-defined]
    root.addHandler(handler)
