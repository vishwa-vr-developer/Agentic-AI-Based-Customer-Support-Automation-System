"""Validated tool parameters."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.models import OrderStatus, RefundReason, RefundStatus, TicketPriority, TicketStatus
from app.services.order_service import DeliveryState

# Order, payment, refund and ticket numbers.
Identifier = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9][A-Za-z0-9\-]{2,49}$")]
Email = Annotated[str, StringConstraints(strip_whitespace=True, max_length=255, pattern=r"^[^@\s]+@[^@\s]+$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Limit = Annotated[int, Field(ge=1, le=50)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Page(Input):
    page: Annotated[int, Field(ge=1, le=100_000)] = 1
    page_size: Annotated[int, Field(ge=1, le=100)] = 20
    newest_first: bool = True


class OrderPage(Page):
    customer_id: uuid.UUID


class TicketPage(Page):
    customer_id: uuid.UUID | None = None
    status: TicketStatus | None = None


class RefundPage(Page):
    customer_id: uuid.UUID | None = None
    status: RefundStatus | None = None


class ConversationPage(Page):
    customer_id: uuid.UUID | None = None
    include_archived: bool = False


class CustomerRef(Input):
    customer_id: uuid.UUID
    limit: Limit = 10


class EmailRef(Input):
    email: Email


class OrderRef(Input):
    order_id: uuid.UUID | None = None
    order_number: Identifier | None = None

    @model_validator(mode="after")
    def _one(self) -> OrderRef:
        if self.order_id is None and not self.order_number:
            raise ValueError("order_id or order_number is required")
        return self


class OrderList(CustomerRef):
    delivery_state: DeliveryState | None = None


class OrderStatusChange(OrderRef):
    status: OrderStatus


class PaymentRef(Input):
    payment_id: uuid.UUID | None = None
    reference: Identifier | None = None

    @model_validator(mode="after")
    def _one(self) -> PaymentRef:
        if self.payment_id is None and not self.reference:
            raise ValueError("payment_id or reference is required")
        return self


class RefundCheck(Input):
    order_number: Identifier
    reason_code: RefundReason = RefundReason.UNSPECIFIED
    amount: Decimal | None = None
    policy_sources: list[str] = Field(default_factory=list, max_length=20)


class RefundSubmission(RefundCheck):
    idempotency_key: str = Field(min_length=1, max_length=200)
    reason_text: str | None = Field(default=None, max_length=4000)
    conversation_id: uuid.UUID | None = None


class RefundList(Input):
    customer_id: uuid.UUID
    order_number: Identifier | None = None
    limit: Limit = 10


class RefundLookup(Input):
    refund_id: uuid.UUID | None = None
    refund_number: Identifier | None = None

    @model_validator(mode="after")
    def _one(self) -> RefundLookup:
        if self.refund_id is None and not self.refund_number:
            raise ValueError("refund_id or refund_number is required")
        return self


class RefundRef(Input):
    refund_number: Identifier


class RefundChange(RefundRef):
    status: RefundStatus
    notes: str = Field(default="", max_length=2000)


class TicketRef(Input):
    ticket_number: Identifier


class NewTicket(Input):
    customer_id: uuid.UUID
    subject: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    description: Text
    category: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z_]{1,50}$")] = "OTHER"
    priority: TicketPriority | None = None


class TicketUpdate(TicketRef):
    status: TicketStatus | None = None
    priority: TicketPriority | None = None
    assigned_agent_id: uuid.UUID | None = None
    auto_assign: bool = False
    note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _something(self) -> TicketUpdate:
        if not (self.status or self.priority or self.assigned_agent_id or self.auto_assign or self.note):
            raise ValueError("nothing to update")
        return self


class TicketStatusChange(TicketRef):
    status: TicketStatus
    note: str | None = Field(default=None, max_length=2000)


class TicketPriorityChange(TicketRef):
    priority: TicketPriority


class TicketAssignment(TicketRef):
    agent_id: uuid.UUID | None = None


class TicketText(TicketRef):
    body: Text


class TicketEscalation(TicketRef):
    reason: Text
    priority: TicketPriority = TicketPriority.HIGH


class ApprovalRef(Input):
    escalation_id: uuid.UUID


class Decision(Input):
    escalation_id: uuid.UUID
    reviewer_id: uuid.UUID
    approved: bool
    notes: str = Field(default="", max_length=2000)
