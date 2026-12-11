"""Optional persistence of execution traces into ``agent_execution_logs``.

The checkpointed state always holds the trace. This recorder additionally writes rows
for admin dashboards. It is best-effort: a logging problem never fails a customer turn.
Rows are written only when the conversation exists in the ``conversations`` table (the
agent service creates it when the database tools are configured). ``metadata.tools`` lists
the tool calls of the step with their outcome.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Protocol

from sqlalchemy.exc import ProgrammingError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import current_request_id
from app.database.connection import safe_error
from app.models import AgentExecutionLog, Conversation, ExecutionStatus

logger = logging.getLogger(__name__)


class TraceRecorder(Protocol):
    def record_turn(self, conversation_id: uuid.UUID, events: list[dict[str, Any]]) -> int: ...


class SqlTraceRecorder:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._factory = session_factory
        self._disabled = False

    def record_turn(self, conversation_id: uuid.UUID, events: list[dict[str, Any]]) -> int:
        """Persist ``events``; returns the number of rows written."""
        if not events or self._disabled:
            return 0
        try:
            with self._factory() as session, session.begin():
                if session.get(Conversation, conversation_id) is None:
                    logger.debug("Trace not persisted: conversation record does not exist")
                    return 0
                session.add_all(
                    AgentExecutionLog(
                        conversation_id=conversation_id,
                        agent_name=event["agent"],
                        output_summary=event.get("decision"),
                        execution_status=ExecutionStatus(event["status"]),
                        execution_time_ms=event.get("duration_ms"),
                        error_message=event.get("error"),
                        meta={
                            "request_id": current_request_id(),
                            "turn_id": event.get("turn_id"),
                            "started_at": event.get("started_at"),
                            "tools": event.get("tools", []),
                        },
                    )
                    for event in events
                )
            return len(events)
        except ProgrammingError as exc:  # tables are missing: the migration has not run
            self._disabled = True
            logger.warning("Trace persistence disabled until restart: %s", safe_error(exc))
            return 0
        except SQLAlchemyError as exc:
            logger.warning("Could not persist execution trace: %s", safe_error(exc))
            return 0
