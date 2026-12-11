"""Values defined by the backend (``app/models/enums.py``), with their display labels.

``backend/tests/test_frontend_contract.py`` fails if these drift apart.
"""

CUSTOMER, SUPPORT_AGENT, ADMIN = "CUSTOMER", "SUPPORT_AGENT", "ADMIN"
STAFF = (SUPPORT_AGENT, ADMIN)

ORDER_PENDING_STATUSES = ("PENDING", "CONFIRMED", "PROCESSING", "SHIPPED", "OUT_FOR_DELIVERY")
TICKET_STATUSES = ("OPEN", "IN_PROGRESS", "WAITING_FOR_CUSTOMER", "ESCALATED", "RESOLVED", "CLOSED")
TICKET_FINISHED = ("RESOLVED", "CLOSED")
TICKET_CATEGORIES = ("ORDER", "PAYMENT", "REFUND", "PRODUCT", "ACCOUNT", "OTHER")
PRIORITIES = ("LOW", "MEDIUM", "HIGH", "URGENT")
REFUND_PENDING_STATUSES = ("REQUESTED", "PENDING_APPROVAL")

REFUND_REASONS = {
    "DEFECTIVE_ITEM": "The item is defective",
    "DAMAGED_ITEM": "The item arrived damaged",
    "WRONG_ITEM": "I received the wrong item",
    "NOT_AS_DESCRIBED": "Not as described",
    "NOT_DELIVERED": "Not delivered",
    "ORDER_CANCELLED": "The order was cancelled",
    "DUPLICATE_CHARGE": "I was charged twice",
    "CHANGED_MIND": "I changed my mind",
    "OTHER": "Something else",
}

LABELS = {
    "PENDING_APPROVAL": "Waiting for approval",
    "OUT_FOR_DELIVERY": "Out for delivery",
    "WAITING_FOR_CUSTOMER": "Waiting for customer",
    "SUPPORT_AGENT": "Support agent",
    "ADMIN": "Administrator",
    "SYSTEM": "Support system",
    "ai_service": "AI service",
    "vector_store": "Vector store",
}

# Badge and table colours.
TONES = {
    **dict.fromkeys(("DELIVERED", "COMPLETED", "SUCCESSFUL", "RESOLVED", "APPROVED", "ok"), "green"),
    **dict.fromkeys(("PENDING", "PENDING_APPROVAL", "REQUESTED", "WAITING_FOR_CUSTOMER", "IN_REVIEW",
                     "HIGH", "PARTIALLY_REFUNDED"), "orange"),
    **dict.fromkeys(("FAILED", "REJECTED", "URGENT", "ESCALATED", "failed"), "red"),
    **dict.fromkeys(("OPEN", "IN_PROGRESS", "CONFIRMED", "PROCESSING", "SHIPPED", "OUT_FOR_DELIVERY",
                     "MEDIUM", "ACTIVE", "PUBLIC"), "blue"),
    **dict.fromkeys(("CLOSED", "CANCELLED", "RETURNED", "REFUNDED", "LOW", "INTERNAL"), "gray"),
}
