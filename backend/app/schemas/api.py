"""Request and response models of the HTTP API.

Request models forbid unknown fields, so a client that sends ``customer_id`` where the
server derives it gets an error instead of being silently ignored. Response models are
also an output filter: a field that is not declared here is not returned. Optional
staff-only fields are omitted when absent (``response_model_exclude_unset``).
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Annotated, Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from app.models import DocumentVisibility, RefundReason, TicketPriority, TicketStatus

T = TypeVar("T")

Reference = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9][A-Za-z0-9\-]{2,49}$")]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
Category = Literal["ORDER", "PAYMENT", "REFUND", "PRODUCT", "ACCOUNT", "OTHER"]


# ---------------------------------------------------------------------- envelope
class ErrorInfo(BaseModel):
    code: str = Field(examples=["RESOURCE_NOT_FOUND"])
    details: Any = None


class ErrorResponse(BaseModel):
    success: Literal[False] = False
    message: str = Field(examples=["The requested resource was not found"])
    data: None = None
    error: ErrorInfo


class Envelope(BaseModel, Generic[T]):
    success: bool = True
    message: str = "Request processed successfully"
    data: T
    error: ErrorInfo | None = None


def ok(data: Any, message: str = "Request processed successfully") -> dict[str, Any]:
    return {"success": True, "message": message, "data": data, "error": None}


class Page(BaseModel, Generic[T]):
    items: list[T]
    page: int
    page_size: int
    total: int


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_validator("*", mode="before")
    @classmethod
    def _no_nul(cls, value: Any) -> Any:
        # PostgreSQL text cannot hold NUL: such a value would fail at, or silently miss, storage.
        if isinstance(value, str) and "\x00" in value:
            raise ValueError("text must not contain NUL characters")
        return value


# -------------------------------------------------------------------------- auth
class TokenResponse(BaseModel):
    """OAuth2 token response (RFC 6749), so it is not wrapped in the envelope."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(description="Seconds until the token expires")


class UserOut(BaseModel):
    user_id: uuid.UUID
    email: str
    full_name: str
    role: str
    customer_id: uuid.UUID | None = None


class PasswordChange(Request):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=10, max_length=128)


# -------------------------------------------------------------------------- chat
class ChatRequest(Request):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"examples": [{"message": "Where is my order?", "conversation_id": None}]},
    )

    message: LongText
    conversation_id: uuid.UUID | None = None


class ChatResponse(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "conversation_id": "7f0c0d5e-2a4b-4a5e-9a55-0d2f6a1c9b10",
        "message": "Your order is currently in transit.",
        "status": "completed",
        "requires_human_approval": False,
        "ticket_id": None,
        "ticket_number": None,
        "sources": [],
        "next_steps": [],
    }]})

    conversation_id: uuid.UUID
    message: str
    status: Literal["completed", "needs_clarification", "escalated", "awaiting_approval", "failed"]
    requires_human_approval: bool
    ticket_id: uuid.UUID | None = None
    ticket_number: str | None = None
    sources: list[str] = Field(default_factory=list, description="Help documents the answer used")
    next_steps: list[str] = Field(default_factory=list)


# ----------------------------------------------------------------- conversations
class ConversationCreate(Request):
    title: Title | None = None


class ConversationOut(BaseModel):
    conversation_id: uuid.UUID
    title: str | None
    status: str
    created_at: str
    customer_id: uuid.UUID | None = None  # staff only
    archived_at: str | None = None  # staff only


class MessageOut(BaseModel):
    message_id: uuid.UUID
    sender: str
    content: str
    created_at: str
    agent_name: str | None = None  # staff only


class ArchivedOut(BaseModel):
    conversation_id: uuid.UUID
    archived: bool


# -------------------------------------------------------- customers, orders, pay
class CustomerOut(BaseModel):
    customer_id: uuid.UUID
    full_name: str
    email: str = Field(description="Masked unless the caller is support staff")
    phone: str | None
    city: str | None
    country: str | None
    member_since: str
    account_active: bool | None = None  # staff lookup only
    email_verified: bool | None = None  # staff lookup only


class ItemOut(BaseModel):
    product_name: str
    quantity: int
    unit_price: Decimal


class OrderSummaryOut(BaseModel):
    order_id: uuid.UUID
    order_number: str
    status: str
    delivery_state: str
    total_amount: Decimal
    currency: str | None
    ordered_at: str


class OrderOut(OrderSummaryOut):
    tracking_number: str | None
    estimated_delivery: str | None
    delivered_at: str | None
    shipping_address: str | None = None
    items: list[ItemOut]


class PaymentOut(BaseModel):
    payment_id: uuid.UUID
    order_id: uuid.UUID
    order_number: str
    transaction_reference: str
    method: str
    status: str
    outcome: str
    amount: Decimal
    currency: str
    transaction_date: str | None
    risk_flags: list[str] | None = None  # staff only


# ----------------------------------------------------------------------- refunds
class RefundCreate(Request):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"examples": [{
            "order_number": "ORD-2026-1001", "reason_code": "DEFECTIVE_ITEM",
            "reason_text": "The left earbud does not charge",
        }]},
    )

    order_number: Reference
    reason_code: RefundReason = RefundReason.UNSPECIFIED
    reason_text: LongText | None = None
    amount: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2,
                                   description="Omit to request the full refundable amount")


class RefundOut(BaseModel):
    refund_id: uuid.UUID
    refund_number: str
    order_number: str
    status: str
    amount: Decimal
    currency: str
    reason_code: str
    requested_at: str
    decided_at: str | None
    money_returned: bool = Field(description="True only after a payment provider confirmed it")
    # staff only
    customer_id: uuid.UUID | None = None
    payment_reference: str | None = None
    reason_text: str | None = None
    evaluation: dict[str, Any] | None = None
    decision_notes: str | None = None
    escalation_id: uuid.UUID | None = None


class RefundSubmissionOut(BaseModel):
    created: bool = Field(description="False when the Idempotency-Key was already used")
    refund: RefundOut | None = Field(description="None when staff must first review the order")
    ticket_number: str | None = None


class Decision(Request):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"reason": "Photos checked"}]})

    reason: Reason


class WorkflowOut(BaseModel):
    resumed: bool = Field(description="True if a paused conversation was resumed")
    status: str = Field(examples=["review_completed", "not_applicable"])
    conversation_id: uuid.UUID | None = None
    customer_message: str | None = None


# --------------------------------------------------------------------- approvals
class ApprovalOut(BaseModel):
    approval_id: uuid.UUID
    ticket_number: str
    status: str
    priority: str
    requires_approval: bool
    customer_id: uuid.UUID
    conversation_id: uuid.UUID | None
    reason: str
    context: dict[str, Any]
    requested_at: str
    expires_at: str | None
    decided_by_id: uuid.UUID | None
    decided_at: str | None
    decision_notes: str | None
    refunds: list[dict[str, Any]] | None = None  # detail view


class ApprovalDecisionOut(BaseModel):
    approval: ApprovalOut
    workflow: WorkflowOut


class RefundDecisionOut(BaseModel):
    refund: RefundOut
    workflow: WorkflowOut


# ----------------------------------------------------------------------- tickets
class TicketCreate(Request):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{
        "subject": "Parcel is late", "description": "It was due on Monday.", "category": "ORDER",
    }]})

    subject: Title
    description: LongText
    category: Category = "OTHER"
    customer_id: uuid.UUID | None = Field(default=None, description="Required for staff, forbidden for customers")
    priority: TicketPriority | None = Field(default=None, description="Staff only; customers get the category rule")


class TicketPatch(Request):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"status": "IN_PROGRESS"}]})

    status: TicketStatus | None = None
    priority: TicketPriority | None = None
    assigned_agent_id: uuid.UUID | None = None
    auto_assign: bool = False
    note: Reason | None = None

    @model_validator(mode="after")
    def _something(self) -> TicketPatch:
        if not (self.status or self.priority or self.assigned_agent_id or self.auto_assign or self.note):
            raise ValueError("nothing to update")
        return self


class TicketMessageCreate(Request):
    body: LongText
    internal: bool = Field(default=False, description="Internal note, staff only")


class TicketEscalate(Request):
    reason: Reason
    priority: TicketPriority | None = Field(default=None, description="Staff only; default HIGH")


class TicketOut(BaseModel):
    ticket_id: uuid.UUID
    ticket_number: str
    subject: str
    category: str
    priority: str
    status: str
    created_at: str
    resolved_at: str | None
    # staff only
    customer_id: uuid.UUID | None = None
    description: str | None = None
    assigned_agent_id: uuid.UUID | None = None
    resolution_notes: str | None = None
    updated_at: str | None = None


class TicketEventOut(BaseModel):
    type: str
    by: str
    message: str | None
    old_value: str | None
    new_value: str | None
    at: str
    internal: bool | None = None  # staff only
    actor_user_id: uuid.UUID | None = None  # staff only


class TicketDetailOut(BaseModel):
    ticket: TicketOut
    history: list[TicketEventOut]


class EscalationOut(BaseModel):
    escalation_id: uuid.UUID
    ticket_number: str
    status: str
    priority: str
    requires_approval: bool
    decided_at: str | None
    reason: str | None = None  # staff only


# ---------------------------------------------------------------- knowledge base
class DocumentOut(BaseModel):
    document_id: uuid.UUID
    document_name: str
    original_filename: str
    file_type: str
    status: str
    visibility: DocumentVisibility
    category: str | None
    version: int
    is_current: bool
    chunk_count: int
    error: str | None = None
    uploaded_by: uuid.UUID
    created_at: str


class UploadOut(BaseModel):
    document_id: uuid.UUID
    document_name: str
    status: str
    duplicate: bool
    version: int
    visibility: DocumentVisibility
    chunk_count: int
    error: str | None = None


class SearchRequest(Request):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    top_k: int | None = Field(default=None, ge=1, le=20)
    category: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    include_internal: bool = False


class SearchHit(BaseModel):
    document_id: uuid.UUID
    document_name: str
    source: str = Field(description="Citation label: document, section and page")
    content: str
    similarity: float


class SearchOut(BaseModel):
    results: list[SearchHit]


# ------------------------------------------------------------------------ health
class HealthOut(BaseModel):
    status: str = Field(examples=["ready"])
    checks: dict[str, str] = Field(default_factory=dict)
    version: str | None = None
