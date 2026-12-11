"""String enumerations stored as VARCHAR + CHECK constraints (see ``str_enum``)."""

from __future__ import annotations

from enum import StrEnum


class UserRole(StrEnum):
    CUSTOMER = "CUSTOMER"
    ADMIN = "ADMIN"
    SUPPORT_AGENT = "SUPPORT_AGENT"


class OrderStatus(StrEnum):
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    PROCESSING = "PROCESSING"
    SHIPPED = "SHIPPED"
    OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"
    RETURNED = "RETURNED"


class PaymentStatus(StrEnum):
    PENDING = "PENDING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    REFUNDED = "REFUNDED"
    PARTIALLY_REFUNDED = "PARTIALLY_REFUNDED"


class TicketPriority(StrEnum):
    """Shared by support tickets and escalation requests."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    URGENT = "URGENT"


class TicketStatus(StrEnum):
    OPEN = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    WAITING_FOR_CUSTOMER = "WAITING_FOR_CUSTOMER"
    ESCALATED = "ESCALATED"
    RESOLVED = "RESOLVED"
    CLOSED = "CLOSED"


class ConversationStatus(StrEnum):
    ACTIVE = "ACTIVE"
    ESCALATED = "ESCALATED"
    CLOSED = "CLOSED"


class SenderType(StrEnum):
    CUSTOMER = "CUSTOMER"
    AI = "AI"
    HUMAN_AGENT = "HUMAN_AGENT"
    SYSTEM = "SYSTEM"


class IngestionStatus(StrEnum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class DocumentVisibility(StrEnum):
    """Who may be answered from a document. INTERNAL never reaches customers."""

    PUBLIC = "PUBLIC"
    INTERNAL = "INTERNAL"


class EscalationStatus(StrEnum):
    PENDING = "PENDING"
    IN_REVIEW = "IN_REVIEW"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    RESOLVED = "RESOLVED"


class ExecutionStatus(StrEnum):
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    TIMEOUT = "TIMEOUT"
    SKIPPED = "SKIPPED"


class RefundStatus(StrEnum):
    """Lifecycle of a refund request. Allowed moves: ``app.core.business_rules``."""

    REQUESTED = "REQUESTED"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"  # authorised; no money has moved
    REJECTED = "REJECTED"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"  # only a payment-provider confirmation may set this
    FAILED = "FAILED"


class RefundReason(StrEnum):
    ORDER_CANCELLED = "ORDER_CANCELLED"
    DEFECTIVE_ITEM = "DEFECTIVE_ITEM"
    DAMAGED_ITEM = "DAMAGED_ITEM"
    WRONG_ITEM = "WRONG_ITEM"
    NOT_AS_DESCRIBED = "NOT_AS_DESCRIBED"
    NOT_DELIVERED = "NOT_DELIVERED"
    CHANGED_MIND = "CHANGED_MIND"
    DUPLICATE_CHARGE = "DUPLICATE_CHARGE"
    OTHER = "OTHER"
    UNSPECIFIED = "UNSPECIFIED"


class ActorType(StrEnum):
    """Who performed an operation."""

    CUSTOMER = "CUSTOMER"  # includes AI agents acting for that customer
    SUPPORT_AGENT = "SUPPORT_AGENT"
    ADMIN = "ADMIN"
    SYSTEM = "SYSTEM"  # automated rules and the escalation step
    PAYMENT_PROVIDER = "PAYMENT_PROVIDER"  # reserved: no integration exists


class TicketEventType(StrEnum):
    CREATED = "CREATED"
    STATUS_CHANGED = "STATUS_CHANGED"
    PRIORITY_CHANGED = "PRIORITY_CHANGED"
    ASSIGNED = "ASSIGNED"
    ESCALATED = "ESCALATED"
    INTERNAL_NOTE = "INTERNAL_NOTE"
    CUSTOMER_MESSAGE = "CUSTOMER_MESSAGE"  # written by the customer
    STAFF_REPLY = "STAFF_REPLY"  # customer-visible message from staff
    DECISION = "DECISION"
