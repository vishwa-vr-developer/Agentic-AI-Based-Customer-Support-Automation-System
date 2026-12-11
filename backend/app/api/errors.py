"""One error format for the whole API, and the mapping from application errors.

Only messages written for callers are returned: never driver errors, stack traces,
configuration names or the values that failed validation.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from app.core import exceptions as errors

logger = logging.getLogger(__name__)


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        details: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message
        self.details, self.headers = details, headers


def error_response(
    status: int,
    code: str,
    message: str,
    details: Any = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    error: dict[str, Any] = {"code": code}
    if details is not None:
        error["details"] = details
    return JSONResponse(
        {"success": False, "message": message, "data": None, "error": error},
        status_code=status,
        headers=headers,
    )


_UNAVAILABLE = (503, "SERVICE_UNAVAILABLE", "The service is temporarily unavailable")
# (status, code, fixed message or None to use the exception's own safe message).
# The first matching class wins, so subclasses come before their bases.
_MAPPING: tuple[tuple[type[Exception], tuple[int, str, str | None]], ...] = (
    (errors.AuthenticationError, (401, "UNAUTHENTICATED", None)),
    (errors.AuthorizationError, (403, "FORBIDDEN", None)),
    (errors.KnowledgeAccessError, (403, "FORBIDDEN", None)),
    (errors.RecordNotFoundError, (404, "RESOURCE_NOT_FOUND", None)),
    (errors.DocumentNotFoundError, (404, "RESOURCE_NOT_FOUND", None)),
    (errors.ConversationAccessError, (404, "RESOURCE_NOT_FOUND", "Conversation not found")),
    (errors.ConflictError, (409, "CONFLICT", None)),
    (errors.InvalidTransitionError, (409, "CONFLICT", None)),
    (errors.HumanReviewError, (409, "CONFLICT", None)),
    (errors.DocumentValidationError, (422, "INVALID_DOCUMENT", None)),
    (errors.InvalidInputError, (422, "VALIDATION_ERROR", None)),
    (errors.GeminiError, _UNAVAILABLE),
    (errors.ConfigurationError, _UNAVAILABLE),
    (errors.DatabaseError, _UNAVAILABLE),
    (errors.CheckpointError, _UNAVAILABLE),
    (errors.RetrievalError, _UNAVAILABLE),
    (SQLAlchemyError, _UNAVAILABLE),
)
_HTTP_CODES = {
    400: "BAD_REQUEST", 401: "UNAUTHENTICATED", 403: "FORBIDDEN", 404: "RESOURCE_NOT_FOUND",
    405: "METHOD_NOT_ALLOWED", 413: "PAYLOAD_TOO_LARGE", 415: "UNSUPPORTED_MEDIA_TYPE",
}


def register_exception_handlers(app: FastAPI) -> None:
    async def api_error(_: Request, exc: ApiError) -> JSONResponse:
        return error_response(exc.status, exc.code, exc.message, exc.details, exc.headers)

    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Field and reason only: the rejected value could be a password.
        details = [
            {"field": ".".join(str(part) for part in e["loc"]), "message": e["msg"]}
            for e in exc.errors()
        ]
        return error_response(422, "VALIDATION_ERROR", "The request is not valid", details)

    async def http_error(_: Request, exc: HTTPException) -> JSONResponse:
        code = _HTTP_CODES.get(exc.status_code, "HTTP_ERROR")
        return error_response(exc.status_code, code, str(exc.detail), headers=exc.headers)

    async def app_error(_: Request, exc: Exception) -> JSONResponse:
        for kind, (status, code, message) in _MAPPING:
            if isinstance(exc, kind):
                if status >= 500:
                    logger.warning("Request failed: %s", type(exc).__name__)
                headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
                return error_response(status, code, message or str(exc), headers=headers)
        logger.error("Unmapped application error: %s", type(exc).__name__)
        return error_response(500, "INTERNAL_ERROR", "Something went wrong on our side")

    app.add_exception_handler(ApiError, api_error)
    app.add_exception_handler(RequestValidationError, validation_error)
    app.add_exception_handler(HTTPException, http_error)
    app.add_exception_handler(errors.AppError, app_error)
    app.add_exception_handler(SQLAlchemyError, app_error)
