"""Common behaviour of the agent tools.

A tool validates its input, runs in exactly one transaction, and always returns a
:class:`ToolResult`: it never raises, and never returns raw database errors. Logs carry
tool name, outcome and timing only.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.authorization import Actor
from app.core.business_rules import BusinessRules
from app.core.exceptions import (
    AuthorizationError,
    ConflictError,
    DatabaseError,
    InvalidInputError,
    InvalidTransitionError,
    RecordNotFoundError,
)
from app.database.connection import safe_error
from app.database.session import session_scope
from app.repositories import audit_repository

logger = logging.getLogger(__name__)

SessionFactory = Callable[[], Session]


class ToolStatus(StrEnum):
    OK = "OK"
    NOT_FOUND = "NOT_FOUND"
    DENIED = "DENIED"  # show customers the same wording as NOT_FOUND
    INVALID_INPUT = "INVALID_INPUT"
    CONFLICT = "CONFLICT"
    ERROR = "ERROR"


_ERRORS: dict[ToolStatus, type[Exception]] = {
    ToolStatus.NOT_FOUND: RecordNotFoundError,
    ToolStatus.DENIED: AuthorizationError,
    ToolStatus.INVALID_INPUT: InvalidInputError,
    ToolStatus.CONFLICT: ConflictError,
    ToolStatus.ERROR: DatabaseError,
}


class ToolResult(BaseModel):
    tool: str
    status: ToolStatus
    data: Any = None  # JSON-serialisable
    message: str = ""
    duration_ms: int = 0

    @property
    def ok(self) -> bool:
        return self.status is ToolStatus.OK

    def unwrap(self) -> Any:
        """``data`` of a successful call; otherwise the matching application error."""
        if self.ok:
            return self.data
        raise _ERRORS[self.status](self.message)

    def log_entry(self) -> dict[str, Any]:
        """Metadata for the execution trace (no data, no customer text)."""
        return {"tool": self.tool, "status": self.status.value, "duration_ms": self.duration_ms}


class ToolBase:
    def __init__(
        self, session_factory: SessionFactory, rules: BusinessRules, *, include_ids: bool = False
    ) -> None:
        self._factory = session_factory
        self.rules = rules
        self.include_ids = include_ids  # record UUIDs in views (API clients only)

    def _run(self, name: str, actor: Actor, operation: Callable[[Session], Any]) -> ToolResult:
        started = time.perf_counter()
        data, status, message = None, ToolStatus.OK, ""
        try:
            with session_scope(self._factory) as session:
                data = operation(session)
        except ValidationError as exc:
            status = ToolStatus.INVALID_INPUT
            fields = sorted({".".join(map(str, e["loc"])) or "input" for e in exc.errors()})
            message = f"Invalid input: {', '.join(fields)}"
        except InvalidInputError as exc:
            status, message = ToolStatus.INVALID_INPUT, str(exc)
        except RecordNotFoundError as exc:
            status, message = ToolStatus.NOT_FOUND, str(exc)
        except AuthorizationError as exc:
            status, message = ToolStatus.DENIED, str(exc)
            self._audit_denied(actor, name)
        except (InvalidTransitionError, ConflictError) as exc:
            status, message = ToolStatus.CONFLICT, str(exc)
        except IntegrityError as exc:
            status, message = ToolStatus.CONFLICT, "The record conflicts with an existing one"
            logger.warning("tool=%s integrity error: %s", name, safe_error(exc))
        except SQLAlchemyError as exc:
            status, message = ToolStatus.ERROR, "The records could not be accessed"
            logger.error("tool=%s database error: %s", name, safe_error(exc))
        except Exception as exc:  # a tool failure must not crash the workflow
            status, message = ToolStatus.ERROR, "The operation could not be completed"
            logger.error("tool=%s failed: %s", name, type(exc).__name__)
        result = ToolResult(
            tool=name, status=status, message=message,
            data=data if status is ToolStatus.OK else None,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
        logger.info(
            "tool=%s status=%s actor=%s duration_ms=%d", name, status.value, actor.type.value, result.duration_ms
        )
        return result

    def _audit_denied(self, actor: Actor, name: str) -> None:
        # A separate transaction: the refused operation has been rolled back.
        try:
            with session_scope(self._factory) as session:
                audit_repository.record(session, actor, "access.denied", "tool", outcome="DENIED", tool=name)
        except Exception as exc:
            logger.warning("Could not audit a denied call: %s", type(exc).__name__)
