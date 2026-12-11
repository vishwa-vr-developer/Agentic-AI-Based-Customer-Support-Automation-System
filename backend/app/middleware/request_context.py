"""Request id, timing, one log line per request, security headers and the last-resort
error handler.

The log line holds the method, route template, status and duration: never headers,
query strings or bodies.
"""

from __future__ import annotations

import logging
import re
import time
import traceback
import uuid

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.errors import error_response
from app.core.logging import request_id_var

logger = logging.getLogger("app.api.request")

REQUEST_ID_HEADER = "X-Request-ID"
_SAFE_ID = re.compile(r"^[A-Za-z0-9\-_.]{8,64}$")


def _route_template(scope: Scope) -> str:
    """The full path with identifiers replaced by their parameter names."""
    path = scope.get("path", "")
    for name, value in scope.get("path_params", {}).items():
        path = path.replace(f"/{value}", f"/{{{name}}}", 1)
    return path[:200]


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        supplied = Headers(scope=scope).get(REQUEST_ID_HEADER, "")
        request_id = supplied if _SAFE_ID.match(supplied) else uuid.uuid4().hex
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        status = 500
        response_started = False

        async def send_wrapper(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                status, response_started = message["status"], True
                headers = MutableHeaders(scope=message)
                headers[REQUEST_ID_HEADER] = request_id
                headers["X-Content-Type-Options"] = "nosniff"
                headers.setdefault("Cache-Control", "no-store")
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception as exc:
            # Location only: the exception message may contain data.
            frames = traceback.extract_tb(exc.__traceback__)[-5:]
            where = " < ".join(f"{f.filename.rsplit('app', 1)[-1]}:{f.lineno}" for f in reversed(frames))
            logger.error("Unhandled %s at %s", type(exc).__name__, where)
            if response_started:
                raise
            response = error_response(500, "INTERNAL_ERROR", "Something went wrong on our side")
            await response(scope, receive, send_wrapper)
        finally:
            path = _route_template(scope)
            duration = int((time.perf_counter() - started) * 1000)
            logger.info(
                "%s %s %d %dms", scope["method"], path, status, duration,
                extra={"fields": {"method": scope["method"], "route": path, "status": status,
                                  "duration_ms": duration}},
            )
            request_id_var.reset(token)
