"""Central business rules: configurable thresholds and lifecycle transition tables.

IMPORTANT: every default here is a DEVELOPMENT DEFAULT chosen so the system can run. None
of them is an official company policy. The refund windows mirror the *fictional* sample
documents in ``knowledge_base/sample_documents``. Override them with environment variables
or the root ``.env`` file before any real use.
"""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.database.config import PROJECT_ROOT
from app.models.enums import OrderStatus, RefundReason, RefundStatus, TicketPriority, TicketStatus

# ------------------------------------------------------------ lifecycles
REFUND_TRANSITIONS: dict[RefundStatus, frozenset[RefundStatus]] = {
    RefundStatus.REQUESTED: frozenset(
        {RefundStatus.PENDING_APPROVAL, RefundStatus.APPROVED, RefundStatus.REJECTED}
    ),
    RefundStatus.PENDING_APPROVAL: frozenset({RefundStatus.APPROVED, RefundStatus.REJECTED}),
    RefundStatus.APPROVED: frozenset({RefundStatus.PROCESSING}),
    RefundStatus.PROCESSING: frozenset({RefundStatus.COMPLETED, RefundStatus.FAILED}),
    RefundStatus.FAILED: frozenset({RefundStatus.PROCESSING, RefundStatus.REJECTED}),
    RefundStatus.REJECTED: frozenset(),
    RefundStatus.COMPLETED: frozenset(),
}

_T = TicketStatus
TICKET_TRANSITIONS: dict[TicketStatus, frozenset[TicketStatus]] = {
    _T.OPEN: frozenset({_T.IN_PROGRESS, _T.WAITING_FOR_CUSTOMER, _T.ESCALATED, _T.RESOLVED, _T.CLOSED}),
    _T.IN_PROGRESS: frozenset({_T.OPEN, _T.WAITING_FOR_CUSTOMER, _T.ESCALATED, _T.RESOLVED}),
    _T.WAITING_FOR_CUSTOMER: frozenset({_T.IN_PROGRESS, _T.ESCALATED, _T.RESOLVED, _T.CLOSED}),
    _T.ESCALATED: frozenset({_T.IN_PROGRESS, _T.WAITING_FOR_CUSTOMER, _T.RESOLVED}),
    _T.RESOLVED: frozenset({_T.IN_PROGRESS, _T.CLOSED}),
    _T.CLOSED: frozenset(),
}

_O = OrderStatus
ORDER_TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    _O.PENDING: frozenset({_O.CONFIRMED, _O.CANCELLED}),
    _O.CONFIRMED: frozenset({_O.PROCESSING, _O.CANCELLED}),
    _O.PROCESSING: frozenset({_O.SHIPPED, _O.CANCELLED}),
    _O.SHIPPED: frozenset({_O.OUT_FOR_DELIVERY, _O.DELIVERED, _O.RETURNED}),
    _O.OUT_FOR_DELIVERY: frozenset({_O.DELIVERED, _O.RETURNED}),
    _O.DELIVERED: frozenset({_O.RETURNED}),
    _O.CANCELLED: frozenset(),
    _O.RETURNED: frozenset(),
}

# Reasons that use the longer window.
FAULT_REASONS = frozenset(
    {RefundReason.DEFECTIVE_ITEM, RefundReason.DAMAGED_ITEM, RefundReason.WRONG_ITEM}
)

_DEFAULT_ALLOWED = frozenset(RefundReason) - {RefundReason.OTHER, RefundReason.UNSPECIFIED}


class BusinessRules(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Days after delivery.
    refund_window_days: int = Field(default=10, ge=0, le=3650)
    refund_defective_window_days: int = Field(default=30, ge=0, le=3650)
    # 0 disables automatic approval: every refund is decided by a human.
    refund_auto_approval_limit: Decimal = Field(default=Decimal("0"), ge=0)
    refund_auto_approval_currency: str = Field(default="INR", pattern=r"^[A-Z]{3}$")
    refund_auto_approval_reasons: Annotated[frozenset[RefundReason], NoDecode] = frozenset(
        {RefundReason.ORDER_CANCELLED}
    )
    # Automatic approval additionally needs a retrieved policy passage.
    refund_auto_approval_requires_policy: bool = True
    refund_allowed_reasons: Annotated[frozenset[RefundReason], NoDecode] = _DEFAULT_ALLOWED
    # Escalation thresholds.
    refund_recent_request_limit: int = Field(default=3, ge=1, le=100)
    refund_recent_request_days: int = Field(default=90, ge=1, le=3650)
    payment_failed_attempts_threshold: int = Field(default=3, ge=1, le=50)
    # An approval request older than this can only be rejected, not approved (0 = no expiry).
    approval_expiry_hours: int = Field(default=168, ge=0, le=8760)
    # Priority of a new ticket by category (JSON object in the environment).
    ticket_category_priorities: dict[str, TicketPriority] = {
        "PAYMENT": TicketPriority.HIGH,
        "REFUND": TicketPriority.MEDIUM,
        "ORDER": TicketPriority.MEDIUM,
        "PRODUCT": TicketPriority.MEDIUM,
        "ACCOUNT": TicketPriority.HIGH,
        "OTHER": TicketPriority.LOW,
    }

    @field_validator("refund_auto_approval_reasons", "refund_allowed_reasons", mode="before")
    @classmethod
    def _split(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip().upper() for item in value.split(",") if item.strip()]
        return value

    def refund_window_for(self, reason: RefundReason) -> int:
        return self.refund_defective_window_days if reason in FAULT_REASONS else self.refund_window_days

    def ticket_priority_for(self, category: str) -> TicketPriority:
        return self.ticket_category_priorities.get(category.upper(), TicketPriority.MEDIUM)


@lru_cache
def get_business_rules() -> BusinessRules:
    return BusinessRules()
