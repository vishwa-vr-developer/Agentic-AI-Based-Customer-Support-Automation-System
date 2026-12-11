"""Entry point to the multi-agent workflow (called by the FastAPI layer).

Trust boundary: ``customer_id``, reviewer identity/role and the verified ``*_context``
arguments must come from authenticated server-side code, never from request bodies a
customer controls.

Concurrency: calls for one conversation are serialised within this process. Running
several worker processes will additionally need a database-level lock per conversation.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphRecursionError
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, StateSnapshot

from app.agents.base import AgentDependencies
from app.agents.human_escalation_agent import case_request
from app.core.authorization import Actor
from app.core.exceptions import (
    CheckpointError,
    ConversationAccessError,
    HumanReviewError,
    InvalidInputError,
)
from app.core.redaction import redact
from app.database.session import get_session_factory
from app.rag.retrieval_service import create_retrieval_service
from app.services.gemini_service import GeminiService
from app.services.response_service import strip_sensitive
from app.models.enums import SenderType, UserRole
from app.schemas.agents import (
    AgentName,
    AgentResponse,
    EscalationSummary,
    HumanDecision,
    ResponseStatus,
)
from app.tools.base import ToolStatus
from app.tools.toolkit import SupportTools
from app.workflows.checkpointing import PostgresCheckpointer, open_postgres_checkpointer
from app.workflows.graph import build_graph
from app.workflows.state import new_turn
from app.workflows.tracing import SqlTraceRecorder, TraceRecorder

logger = logging.getLogger(__name__)

MAX_MESSAGE_CHARS = 4000
UNAVAILABLE_MESSAGE = (
    "I'm sorry, something went wrong while handling your request. Please try again shortly "
    "or contact our support team."
)
STILL_UNDER_REVIEW_MESSAGE = (
    "Your earlier request is still being reviewed by our support team. "
    "The decision will appear in this conversation once it is made."
)
_STAFF = (UserRole.SUPPORT_AGENT, UserRole.ADMIN)


class AgentService:
    def __init__(
        self,
        deps: AgentDependencies | None = None,
        checkpointer: BaseCheckpointSaver | None = None,
        trace_recorder: TraceRecorder | None = None,
    ) -> None:
        self.deps = deps
        self._checkpointer = checkpointer
        self._owned_checkpointer: PostgresCheckpointer | None = None
        self.trace_recorder = trace_recorder
        self._graph: CompiledStateGraph | None = None
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    # ------------------------------------------------------------ lifecycle
    def initialize_agent_graph(self) -> CompiledStateGraph:
        """Compile the graph once, opening the PostgreSQL checkpointer if none was given."""
        with self._guard:
            if self._graph is None:
                if self.deps is None:  # application wiring: database tools, RAG unless disabled
                    gemini = GeminiService()
                    self.deps = AgentDependencies.create(
                        gemini=gemini,
                        retriever=create_retrieval_service(gemini=gemini),
                        tools=SupportTools.create(),
                    )
                if self._checkpointer is None:
                    self._owned_checkpointer = open_postgres_checkpointer()
                    self._checkpointer = self._owned_checkpointer.saver
                    # Application setup (no injected storage): also log traces to the database.
                    self.trace_recorder = self.trace_recorder or SqlTraceRecorder(get_session_factory())
                self._graph = build_graph(self.deps, self._checkpointer)
            return self._graph

    def close(self) -> None:
        if self._owned_checkpointer is not None:
            self._owned_checkpointer.close()
            self._owned_checkpointer, self._checkpointer, self._graph = None, None, None

    # -------------------------------------------------------------- helpers
    def _config(self, conversation_id: uuid.UUID) -> dict[str, Any]:
        assert self.deps is not None
        return {
            "configurable": {"thread_id": str(conversation_id)},
            "recursion_limit": self.deps.settings.agent_recursion_limit,
        }

    def _lock(self, conversation_id: uuid.UUID) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(str(conversation_id), threading.Lock())

    def _snapshot(self, conversation_id: uuid.UUID) -> StateSnapshot:
        graph = self.initialize_agent_graph()
        try:
            return graph.get_state(self._config(conversation_id))
        except Exception as exc:
            logger.error("Checkpoint read failed: %s", type(exc).__name__)
            raise CheckpointError("Could not load the conversation state") from exc

    @staticmethod
    def _awaiting_review(snapshot: StateSnapshot) -> bool:
        return AgentName.HUMAN_REVIEW.value in (snapshot.next or ())

    @staticmethod
    def _failed(conversation_id: uuid.UUID) -> AgentResponse:
        return AgentResponse(
            conversation_id=conversation_id, response=UNAVAILABLE_MESSAGE, status=ResponseStatus.FAILED
        )

    def _to_response(self, conversation_id: uuid.UUID, snapshot: StateSnapshot) -> AgentResponse:
        values = snapshot.values
        status = values.get("response_status")
        if not values.get("generated_response") or not status:
            return self._failed(conversation_id)
        return AgentResponse(
            conversation_id=conversation_id,
            response=values["generated_response"],
            status=ResponseStatus(status),
            intent=values.get("classified_intent"),
            escalated=bool(values.get("escalation")),
            awaiting_human_review=self._awaiting_review(snapshot),
            ticket_number=(values.get("escalation") or {}).get("ticket_number"),
            sources=values.get("response_sources", []),
            next_steps=values.get("next_steps", []),
        )

    def _run(
        self, conversation_id: uuid.UUID, graph_input: Any, previous: StateSnapshot
    ) -> AgentResponse:
        graph = self.initialize_agent_graph()
        try:
            graph.invoke(graph_input, self._config(conversation_id))
            snapshot = self._snapshot(conversation_id)
        except GraphRecursionError:
            logger.error("Recursion limit reached for a conversation")
            return self._failed(conversation_id)
        except Exception as exc:  # checkpoint/database failures and anything unforeseen
            logger.error("Workflow execution failed: %s", type(exc).__name__)
            return self._failed(conversation_id)
        self._persist_trace(conversation_id, previous, snapshot)
        return self._to_response(conversation_id, snapshot)

    def _persist_trace(
        self, conversation_id: uuid.UUID, previous: StateSnapshot, current: StateSnapshot
    ) -> None:
        """Record only the events added by this run (a resumed turn has older ones)."""
        if self.trace_recorder is None:
            return
        seen = previous.values.get("execution_trace", [])
        events = [e for e in current.values.get("execution_trace", []) if e not in seen]
        try:
            self.trace_recorder.record_turn(conversation_id, events)
        except Exception as exc:
            logger.warning("Trace recorder failed: %s", type(exc).__name__)

    # ------------------------------------------------------- database records
    def _start_record(
        self, conversation_id: uuid.UUID, customer_id: uuid.UUID, message: str, turn_id: str | None = None
    ) -> None:
        """Create the conversation record and store the customer's message.

        Raises:
            ConversationAccessError: unknown customer, or another customer's conversation.
        """
        if self.deps is None or self.deps.tools is None:
            return
        stored = self.deps.tools.conversations.record_message(
            Actor.customer(customer_id), conversation_id, customer_id, SenderType.CUSTOMER, message,
            meta={"turn_id": turn_id} if turn_id else None,
        )
        if stored.status in (ToolStatus.DENIED, ToolStatus.NOT_FOUND):
            raise ConversationAccessError("This conversation is not available for this customer")
        # A database outage is not fatal here: the agents report what they cannot read.

    def _record_reply(self, customer_id: uuid.UUID, response: AgentResponse) -> AgentResponse:
        if self.deps is not None and self.deps.tools is not None:
            self.deps.tools.conversations.record_message(
                Actor.customer(customer_id), response.conversation_id, customer_id, SenderType.AI,
                response.response, agent_name=AgentName.RESPONSE.value,
                meta={"status": response.status.value}, escalated=response.escalated,
            )
        return response

    def _record_decision(self, snapshot: StateSnapshot, decision: HumanDecision) -> None:
        """Store the staff decision before the graph moves on.

        Raises:
            HumanReviewError: the decision could not be recorded; the request stays pending.
        """
        if self.deps is None or self.deps.tools is None:
            return
        approvals = self.deps.tools.approvals
        case = dict(snapshot.values.get("escalation") or {})
        escalation_id = case.get("escalation_id")
        if escalation_id is None:  # storing it failed during the turn: store it now
            stored = approvals.open_case(case_request(snapshot.values, EscalationSummary.model_validate(case)))
            if not stored.ok:
                raise HumanReviewError("The approval request could not be stored; it is still pending")
            escalation_id = stored.data["escalation_id"]
        recorded = approvals.decide(
            Actor.staff(decision.reviewer_id, decision.reviewer_role),
            escalation_id=escalation_id, reviewer_id=decision.reviewer_id,
            approved=decision.approved, notes=redact(decision.notes),
        )
        if not recorded.ok:
            reason = recorded.message if recorded.status is not ToolStatus.ERROR else "database unavailable"
            raise HumanReviewError(f"The decision was not recorded: {reason}")

    # ------------------------------------------------------------ public API
    def process_customer_message(
        self,
        *,
        conversation_id: uuid.UUID,
        customer_id: uuid.UUID,
        message: str,
        order_context: dict[str, Any] | None = None,
        payment_context: dict[str, Any] | None = None,
        refund_context: dict[str, Any] | None = None,
        retrieved_documents: list[dict[str, Any]] | None = None,
    ) -> AgentResponse:
        """Handle one customer message on the conversation's persistent thread.

        Raises:
            InvalidInputError: empty message.
            ConversationAccessError: the conversation belongs to another customer.
            CheckpointError: conversation state cannot be read.
        """
        if not message or not message.strip():
            raise InvalidInputError("The customer message must not be empty")
        # Card numbers, keys and passwords are masked BEFORE anything is stored, and
        # credential fields are removed from backend data (everything here is checkpointed).
        message = redact(message.strip()[:MAX_MESSAGE_CHARS])

        with self._lock(conversation_id):
            snapshot = self._snapshot(conversation_id)
            owner = snapshot.values.get("customer_id")
            if owner is not None and owner != str(customer_id):
                raise ConversationAccessError("This conversation belongs to another customer")
            if self._awaiting_review(snapshot):
                # Running the graph now would discard the pending approval step.
                self._start_record(conversation_id, customer_id, message)
                return self._record_reply(customer_id, AgentResponse(
                    conversation_id=conversation_id,
                    response=STILL_UNDER_REVIEW_MESSAGE,
                    status=ResponseStatus.AWAITING_HUMAN_REVIEW,
                    escalated=True,
                    awaiting_human_review=True,
                    ticket_number=(snapshot.values.get("escalation") or {}).get("ticket_number"),
                ))
            turn = new_turn(
                conversation_id=conversation_id,
                customer_id=customer_id,
                message=message,
                order_context=strip_sensitive(order_context),
                payment_context=strip_sensitive(payment_context),
                refund_context=strip_sensitive(refund_context),
                retrieved_documents=retrieved_documents,
            )
            self._start_record(conversation_id, customer_id, message, turn["turn_id"])
            return self._record_reply(customer_id, self._run(conversation_id, turn, snapshot))

    def resume_human_review(self, conversation_id: uuid.UUID, decision: HumanDecision) -> AgentResponse:
        """Submit a staff decision for a paused conversation.

        Raises:
            HumanReviewError: the reviewer is not staff, or nothing is awaiting review.
        """
        if not decision.is_staff:
            raise HumanReviewError("Only support staff or administrators can review requests")
        with self._lock(conversation_id):
            snapshot = self._snapshot(conversation_id)
            if not self._awaiting_review(snapshot):
                raise HumanReviewError("This conversation has no request awaiting review")
            return self._resume(conversation_id, snapshot, decision)

    def decide_approval(
        self,
        conversation_id: uuid.UUID,
        decision: HumanDecision,
        *,
        escalation_id: uuid.UUID,
        idempotency_key: str | None = None,
    ) -> AgentResponse | None:
        """Resume the conversation only if it is paused for exactly this approval request.

        Returns None (and changes nothing) if it is not, so that a decision can never be
        applied to a different request.

        Raises:
            HumanReviewError: the reviewer is not staff, or the decision was refused.
        """
        if not decision.is_staff:
            raise HumanReviewError("Only support staff or administrators can review requests")
        with self._lock(conversation_id):
            snapshot = self._snapshot(conversation_id)
            if not self._awaiting_review(snapshot):
                return None
            paused_on = (snapshot.values.get("escalation") or {}).get("escalation_id")
            turn_key = f"{conversation_id}:{snapshot.values.get('turn_id')}"
            if paused_on != str(escalation_id) and not (paused_on is None and idempotency_key == turn_key):
                return None
            return self._resume(conversation_id, snapshot, decision)

    def _resume(
        self, conversation_id: uuid.UUID, snapshot: StateSnapshot, decision: HumanDecision
    ) -> AgentResponse:
        """Record the decision, then resume. The caller holds the conversation lock."""
        logger.info("Human review decision received: approved=%s", decision.approved)
        self._record_decision(snapshot, decision)
        record = decision.model_dump(mode="json") | {"notes": redact(decision.notes)}
        resume = Command(resume=record)
        customer_id = uuid.UUID(snapshot.values["customer_id"])
        return self._record_reply(customer_id, self._run(conversation_id, resume, snapshot))

    def get_conversation_state(
        self, conversation_id: uuid.UUID, *, requester_role: UserRole
    ) -> dict[str, Any] | None:
        """Full internal state, for staff tools only. None if the thread does not exist."""
        if requester_role not in _STAFF:
            raise ConversationAccessError("Internal conversation state is restricted to staff")
        values = self._snapshot(conversation_id).values
        return dict(values) if values else None

    def get_execution_trace(
        self, conversation_id: uuid.UUID, *, requester_role: UserRole
    ) -> list[dict[str, Any]]:
        state = self.get_conversation_state(conversation_id, requester_role=requester_role)
        return list(state.get("execution_trace", [])) if state else []

    # --------------------------------------------------------------- async
    async def aprocess_customer_message(self, **kwargs: Any) -> AgentResponse:
        """Non-blocking variant for async frameworks (runs in a worker thread)."""
        return await asyncio.to_thread(self.process_customer_message, **kwargs)

    async def aresume_human_review(self, conversation_id: uuid.UUID, decision: HumanDecision) -> AgentResponse:
        return await asyncio.to_thread(self.resume_human_review, conversation_id, decision)
