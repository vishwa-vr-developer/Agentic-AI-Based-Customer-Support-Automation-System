"""Pydantic contracts of the LangGraph agents and of the agent service.

Agents store these in the graph state as plain JSON (``model_dump(mode="json")``) so
that checkpoints stay portable across code changes.
"""

from __future__ import annotations

import uuid
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import EscalationStatus, TicketPriority, UserRole


class AgentName(StrEnum):
    CLASSIFICATION = "query_classification"
    SENTIMENT = "sentiment_analysis"
    SUPERVISOR = "supervisor"
    CUSTOMER = "customer"
    ORDER = "order"
    PAYMENT = "payment"
    REFUND = "refund"
    KNOWLEDGE = "knowledge_base"
    ESCALATION = "human_escalation"
    HUMAN_REVIEW = "human_review"
    RESPONSE = "response_generation"


class Route(StrEnum):
    CUSTOMER = "customer"
    ORDER = "order"
    PAYMENT = "payment"
    REFUND = "refund"
    KNOWLEDGE = "knowledge_base"
    ESCALATE = "human_escalation"
    RESPOND = "response_generation"


class FrustrationLevel(StrEnum):
    LOW = "LOW_FRUSTRATION"
    MEDIUM = "MEDIUM_FRUSTRATION"
    HIGH = "HIGH_FRUSTRATION"


class ResultStatus(StrEnum):
    NEEDS_INFORMATION = "NEEDS_INFORMATION"
    LOOKUP_PENDING = "LOOKUP_PENDING"  # request prepared; no database tools configured
    NOT_FOUND = "NOT_FOUND"  # no such record for this customer
    DATA_AVAILABLE = "DATA_AVAILABLE"
    RETRIEVAL_UNAVAILABLE = "RETRIEVAL_UNAVAILABLE"  # RAG arrives in Phase 5
    NO_RELEVANT_DOCUMENTS = "NO_RELEVANT_DOCUMENTS"
    FAILED = "FAILED"


class AgentResult(BaseModel):
    """What a specialist reports back to the Supervisor."""

    agent: AgentName
    status: ResultStatus
    summary: str
    verified: bool = False  # True only when built from verified backend data
    missing_information: list[str] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)


class RoutingDecision(BaseModel):
    route: Route
    plan: list[Route] = Field(default_factory=list)
    reason: str  # internal; never shown to customers
    needs_clarification: bool = False
    greeting: bool = False
    escalate: bool = False
    priority: str | None = None


# ------------------------------------------------------------- specialist I/O
class CustomerOperation(StrEnum):
    ACCOUNT = "ACCOUNT"
    ORDER_HISTORY = "ORDER_HISTORY"
    TICKET_HISTORY = "TICKET_HISTORY"
    TICKET_STATUS = "TICKET_STATUS"


class CustomerLookupRequest(BaseModel):
    customer_id: uuid.UUID
    operation: CustomerOperation
    ticket_number: str | None = None


class OrderOperation(StrEnum):
    STATUS = "STATUS"
    TRACKING = "TRACKING"
    DELIVERY_ESTIMATE = "DELIVERY_ESTIMATE"
    DETAILS = "DETAILS"


class OrderLookupRequest(BaseModel):
    customer_id: uuid.UUID
    operation: OrderOperation
    order_number: str | None = None


class PaymentOperation(StrEnum):
    STATUS = "STATUS"
    FAILURE_INVESTIGATION = "FAILURE_INVESTIGATION"
    PENDING_CHECK = "PENDING_CHECK"
    CONFIRMATION = "CONFIRMATION"
    HISTORY = "HISTORY"


class PaymentLookupRequest(BaseModel):
    customer_id: uuid.UUID
    operation: PaymentOperation
    order_number: str | None = None
    payment_reference: str | None = None


class RefundOperation(StrEnum):
    NEW_REQUEST = "NEW_REQUEST"
    ELIGIBILITY = "ELIGIBILITY"  # a question: check the rules, record nothing
    STATUS = "STATUS"
    HISTORY = "HISTORY"


class RefundRecommendation(StrEnum):
    """A recommendation is advice to a human, never a transaction."""

    NONE = "NONE"
    ELIGIBLE_PENDING_APPROVAL = "ELIGIBLE_PENDING_APPROVAL"
    AUTO_APPROVED = "AUTO_APPROVED"  # by the configured rules; no money has moved
    NOT_ELIGIBLE = "NOT_ELIGIBLE"
    MANUAL_REVIEW = "MANUAL_REVIEW"


class RefundEvaluationRequest(BaseModel):
    customer_id: uuid.UUID
    operation: RefundOperation
    order_number: str | None = None
    reason: str


class RetrievalRequest(BaseModel):
    query: str = Field(min_length=1)
    top_k: int | None = Field(default=None, ge=1, le=20)  # None = RAG_TOP_K
    similarity_threshold: float | None = None  # None = RAG_SIMILARITY_THRESHOLD
    category: str | None = None
    document_ids: list[uuid.UUID] | None = None


class RetrievedDocument(BaseModel):
    source: str = Field(min_length=1)  # customer-safe citation label
    content: str = Field(min_length=1)
    similarity: float | None = None
    chunk_id: str | None = None
    document_id: str | None = None
    document_name: str | None = None
    page_number: int | None = None
    section_title: str | None = None


# ----------------------------------------------------------------- escalation
class EscalationPriority(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"

    def to_ticket_priority(self) -> TicketPriority:
        """Mapping onto the database enum."""
        return TicketPriority.URGENT if self is EscalationPriority.CRITICAL else TicketPriority(self.value)


class CaseStatus(StrEnum):
    PENDING = "PENDING"
    ASSIGNED = "ASSIGNED"
    IN_PROGRESS = "IN_PROGRESS"
    RESOLVED = "RESOLVED"

    def to_db_status(self) -> EscalationStatus:
        return {
            CaseStatus.PENDING: EscalationStatus.PENDING,
            CaseStatus.ASSIGNED: EscalationStatus.IN_REVIEW,
            CaseStatus.IN_PROGRESS: EscalationStatus.IN_REVIEW,
            CaseStatus.RESOLVED: EscalationStatus.RESOLVED,
        }[self]


class EscalationSummary(BaseModel):
    customer_query: str
    detected_intent: str | None = None
    customer_sentiment: str | None = None
    frustration_level: str | None = None
    conversation_summary: str
    actions_attempted: list[str] = Field(default_factory=list)
    reason: str
    priority: EscalationPriority
    required_human_action: str
    status: CaseStatus = CaseStatus.PENDING
    requires_approval: bool = False
    # Database record (None/False when no database tools are configured).
    escalation_id: str | None = None
    ticket_number: str | None = None
    recorded: bool | None = None  # False = storing the case failed


class HumanDecision(BaseModel):
    """A reviewer's decision. Identity and role must come from server-side authentication."""

    model_config = ConfigDict(extra="forbid")

    approved: bool
    reviewer_id: uuid.UUID
    reviewer_role: UserRole
    notes: str = Field(default="", max_length=2000)

    @property
    def is_staff(self) -> bool:
        return self.reviewer_role in (UserRole.SUPPORT_AGENT, UserRole.ADMIN)


class ReviewStatus(StrEnum):
    NOT_REQUIRED = "NOT_REQUIRED"
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class ResponseStatus(StrEnum):
    ANSWERED = "ANSWERED"
    CLARIFICATION_NEEDED = "CLARIFICATION_NEEDED"
    ESCALATED = "ESCALATED"
    AWAITING_HUMAN_REVIEW = "AWAITING_HUMAN_REVIEW"
    REVIEW_COMPLETED = "REVIEW_COMPLETED"
    FAILED = "FAILED"


class AgentResponse(BaseModel):
    """Customer-safe result of one turn. Contains no traces, errors or internal reasoning."""

    conversation_id: uuid.UUID
    response: str
    status: ResponseStatus
    intent: str | None = None
    escalated: bool = False
    awaiting_human_review: bool = False
    ticket_number: str | None = None  # the ticket opened for this turn, if any
    sources: list[str] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
