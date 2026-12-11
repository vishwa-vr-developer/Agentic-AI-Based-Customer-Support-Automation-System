"""Idempotent development seed data (entirely fictional).

Every record is looked up by its natural key (email, order number, payment reference,
ticket number, ...) and only inserted when missing, so the seed can be run repeatedly.
Existing rows are never modified. Messages are only created together with a newly
created conversation.

SECURITY NOTES
* Emails use the reserved ``example.com`` domain; phone numbers/addresses are made up.
* ``hashed_password`` is an explicit *unusable* marker, not a real hash: nobody can log
  in with the seed accounts until Phase 7 introduces password hashing and a proper
  way to set credentials. No payment credentials of any kind are stored.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Conversation,
    ConversationStatus,
    Customer,
    Message,
    Order,
    OrderItem,
    OrderStatus,
    Payment,
    PaymentStatus,
    Product,
    SenderType,
    SupportTicket,
    TicketPriority,
    TicketStatus,
    User,
    UserRole,
)

logger = logging.getLogger(__name__)

UNUSABLE_PASSWORD_HASH = "!seed-account-no-login"

STAFF = [
    ("admin@example.com", "Asha Verma (Admin)", UserRole.ADMIN),
    ("agent@example.com", "Daniel Joseph (Support)", UserRole.SUPPORT_AGENT),
]

CUSTOMERS = [
    ("aarav.mehta@example.com", "Aarav Mehta", "+91-555-0101", "12 Marine Drive", "Mumbai", "Maharashtra", "400001"),
    ("priya.nair@example.com", "Priya Nair", "+91-555-0102", "48 Lake View Road", "Bengaluru", "Karnataka", "560001"),
    ("rohan.das@example.com", "Rohan Das", "+91-555-0103", "7 Park Street", "Kolkata", "West Bengal", "700016"),
    ("sneha.kapoor@example.com", "Sneha Kapoor", "+91-555-0104", "221 Connaught Place", "Delhi", "Delhi", "110001"),
    ("karthik.iyer@example.com", "Karthik Iyer", "+91-555-0105", "9 Anna Salai", "Chennai", "Tamil Nadu", "600002"),
]

PRODUCTS = [
    ("Wireless Earbuds Pro", "Noise-cancelling Bluetooth earbuds, 24h battery.", "Audio", "4999.00", 120),
    ("Smart Fitness Band", "Heart-rate and sleep tracking, 7-day battery.", "Wearables", "2999.00", 200),
    ("Portable Bluetooth Speaker", "Water-resistant 20W speaker.", "Audio", "3499.00", 80),
    ("Laptop Backpack 15.6in", "Anti-theft backpack with USB charging port.", "Accessories", "1799.00", 150),
    ("USB-C Fast Charger 65W", "GaN wall charger with two USB-C ports.", "Accessories", "1299.00", 300),
]

# (order_number, customer index, status, total, days ago, tracking number)
ORDERS = [
    ("ORD-2026-1001", 0, OrderStatus.DELIVERED, "4999.00", 30, "TRK-100001"),
    ("ORD-2026-1002", 0, OrderStatus.SHIPPED, "4298.00", 3, "TRK-100002"),
    ("ORD-2026-1003", 1, OrderStatus.DELIVERED, "3499.00", 20, "TRK-100003"),
    ("ORD-2026-1004", 1, OrderStatus.PROCESSING, "1799.00", 1, None),
    ("ORD-2026-1005", 2, OrderStatus.CANCELLED, "4999.00", 10, None),
    ("ORD-2026-1006", 2, OrderStatus.OUT_FOR_DELIVERY, "3499.00", 5, "TRK-100006"),
    ("ORD-2026-1007", 3, OrderStatus.RETURNED, "2999.00", 25, "TRK-100007"),
    ("ORD-2026-1008", 3, OrderStatus.PENDING, "1299.00", 0, None),
    ("ORD-2026-1009", 4, OrderStatus.DELIVERED, "6798.00", 15, "TRK-100009"),
    ("ORD-2026-1010", 4, OrderStatus.CONFIRMED, "4298.00", 2, None),
]

# order number -> [(product name, quantity)]; line totals add up to the order total
ORDER_ITEMS = {
    "ORD-2026-1001": [("Wireless Earbuds Pro", 1)],
    "ORD-2026-1002": [("Smart Fitness Band", 1), ("USB-C Fast Charger 65W", 1)],
    "ORD-2026-1003": [("Portable Bluetooth Speaker", 1)],
    "ORD-2026-1004": [("Laptop Backpack 15.6in", 1)],
    "ORD-2026-1005": [("Wireless Earbuds Pro", 1)],
    "ORD-2026-1006": [("Portable Bluetooth Speaker", 1)],
    "ORD-2026-1007": [("Smart Fitness Band", 1)],
    "ORD-2026-1008": [("USB-C Fast Charger 65W", 1)],
    "ORD-2026-1009": [("Wireless Earbuds Pro", 1), ("Laptop Backpack 15.6in", 1)],
    "ORD-2026-1010": [("Smart Fitness Band", 1), ("USB-C Fast Charger 65W", 1)],
}

# (reference, order number, method, status, amount, days ago)
PAYMENTS = [
    ("PAY-A1001", "ORD-2026-1001", "CREDIT_CARD", PaymentStatus.COMPLETED, "4999.00", 30),
    ("PAY-A1002", "ORD-2026-1002", "UPI", PaymentStatus.COMPLETED, "4298.00", 3),
    ("PAY-A1003", "ORD-2026-1003", "DEBIT_CARD", PaymentStatus.COMPLETED, "3499.00", 20),
    ("PAY-A1004-F", "ORD-2026-1004", "CREDIT_CARD", PaymentStatus.FAILED, "1799.00", 1),
    ("PAY-A1004", "ORD-2026-1004", "UPI", PaymentStatus.COMPLETED, "1799.00", 1),
    ("PAY-A1005", "ORD-2026-1005", "NET_BANKING", PaymentStatus.REFUNDED, "4999.00", 10),
    ("PAY-A1006", "ORD-2026-1006", "CASH_ON_DELIVERY", PaymentStatus.PENDING, "3499.00", 5),
    ("PAY-A1007", "ORD-2026-1007", "CREDIT_CARD", PaymentStatus.REFUNDED, "2999.00", 25),
    ("PAY-A1008", "ORD-2026-1008", "UPI", PaymentStatus.PENDING, "1299.00", 0),
    ("PAY-A1009", "ORD-2026-1009", "CREDIT_CARD", PaymentStatus.COMPLETED, "6798.00", 15),
    ("PAY-A1010", "ORD-2026-1010", "WALLET", PaymentStatus.COMPLETED, "4298.00", 2),
]

# (ticket number, customer idx, subject, description, category, priority, status, assigned?, notes)
TICKETS = [
    ("TCK-2026-0001", 0, "Shipment delayed", "Order ORD-2026-1002 was due yesterday and has not arrived.",
     "ORDER", TicketPriority.HIGH, TicketStatus.IN_PROGRESS, True, None),
    ("TCK-2026-0002", 1, "Charged but order shows processing", "My first payment failed but money may have been debited.",
     "PAYMENT", TicketPriority.HIGH, TicketStatus.OPEN, False, None),
    ("TCK-2026-0003", 2, "Refund for cancelled order", "I cancelled ORD-2026-1005 and want my refund.",
     "REFUND", TicketPriority.MEDIUM, TicketStatus.RESOLVED, True, "Refund issued to the original payment method."),
    ("TCK-2026-0004", 3, "Return pickup", "Please arrange pickup for the returned fitness band.",
     "REFUND", TicketPriority.MEDIUM, TicketStatus.WAITING_FOR_CUSTOMER, True, None),
    ("TCK-2026-0005", 4, "Earbuds stopped charging", "The left earbud does not charge after two weeks.",
     "PRODUCT", TicketPriority.URGENT, TicketStatus.OPEN, False, None),
    ("TCK-2026-0006", 4, "Invoice copy needed", "Please send a GST invoice for ORD-2026-1009.",
     "OTHER", TicketPriority.LOW, TicketStatus.CLOSED, True, "Invoice emailed to the customer."),
]

# (customer idx, title, status, [(sender, agent_name, content, metadata)])
CONVERSATIONS = [
    (0, "Where is my order?", ConversationStatus.ACTIVE, [
        (SenderType.CUSTOMER, None, "Hi, where is my order ORD-2026-1002?", {}),
        (SenderType.AI, "order_agent", "Your order is shipped with tracking number TRK-100002.", {"intent": "order_status"}),
        (SenderType.CUSTOMER, None, "When will it arrive?", {}),
        (SenderType.AI, "response_agent", "It is expected within 2 days.", {"intent": "order_status"}),
    ]),
    (1, "Payment problem", ConversationStatus.ESCALATED, [
        (SenderType.CUSTOMER, None, "My card payment failed but I was charged.", {}),
        (SenderType.AI, "payment_agent", "I found a failed attempt and a completed UPI payment for ORD-2026-1004.", {"intent": "payment_issue"}),
        (SenderType.SYSTEM, None, "Conversation escalated to a human agent.", {"reason": "possible duplicate charge"}),
    ]),
    (2, "Refund for cancelled order", ConversationStatus.CLOSED, [
        (SenderType.CUSTOMER, None, "I cancelled my order, how do I get a refund?", {}),
        (SenderType.AI, "refund_agent", "Your refund has been processed to the original payment method.", {"intent": "refund_request"}),
        (SenderType.CUSTOMER, None, "Thanks!", {}),
    ]),
    (3, "Return policy question", ConversationStatus.ACTIVE, [
        (SenderType.CUSTOMER, None, "What is your return policy for wearables?", {}),
        (SenderType.AI, "knowledge_base_agent", "Wearables can be returned within 15 days of delivery.", {"intent": "policy_question"}),
    ]),
    (4, "Defective earbuds", ConversationStatus.ACTIVE, [
        (SenderType.CUSTOMER, None, "My earbuds stopped charging!", {"sentiment": "negative"}),
        (SenderType.AI, "response_agent", "I'm sorry about that. I've opened ticket TCK-2026-0005.", {"intent": "complaint"}),
    ]),
]


def _get_or_create_user(session: Session, email: str, full_name: str, role: UserRole, counts: dict[str, int]) -> User:
    user = session.scalar(select(User).where(User.email == email))
    if user is None:
        user = User(
            email=email, hashed_password=UNUSABLE_PASSWORD_HASH, full_name=full_name,
            role=role, is_active=True, is_verified=True,
        )
        session.add(user)
        session.flush()
        counts["users"] += 1
    return user


def seed_database(session: Session) -> dict[str, int]:
    """Insert missing seed rows and return how many of each kind were created.

    The caller owns the transaction (use ``session_scope()``).
    """
    counts = {k: 0 for k in (
        "users", "customers", "products", "orders", "order_items", "payments",
        "support_tickets", "conversations", "messages",
    )}
    now = datetime.now(UTC)

    admin = _get_or_create_user(session, *STAFF[0], counts)  # noqa: F841 (kept for clarity)
    agent = _get_or_create_user(session, *STAFF[1], counts)

    customers: list[Customer] = []
    for email, name, phone, address, city, state, postal in CUSTOMERS:
        user = _get_or_create_user(session, email, name, UserRole.CUSTOMER, counts)
        customer = session.scalar(select(Customer).where(Customer.user_id == user.id))
        if customer is None:
            customer = Customer(
                user_id=user.id, phone=phone, address=address, city=city,
                state=state, postal_code=postal, country="India",
            )
            session.add(customer)
            session.flush()
            counts["customers"] += 1
        customers.append(customer)

    for name, description, category, price, stock in PRODUCTS:
        if session.scalar(select(Product.id).where(Product.product_name == name)) is None:
            session.add(Product(
                product_name=name, description=description, category=category,
                price=Decimal(price), stock_quantity=stock, is_active=True,
            ))
            counts["products"] += 1

    orders: dict[str, Order] = {}
    for number, cust_idx, status, total, days_ago, tracking in ORDERS:
        order = session.scalar(select(Order).where(Order.order_number == number))
        if order is None:
            customer = customers[cust_idx]
            ordered_at = now - timedelta(days=days_ago)
            order = Order(
                customer_id=customer.id, order_number=number, order_status=status,
                total_amount=Decimal(total),
                shipping_address=f"{customer.address}, {customer.city}, {customer.state} {customer.postal_code}",
                tracking_number=tracking,
                estimated_delivery=(ordered_at + timedelta(days=5)).date() if tracking else None,
                ordered_at=ordered_at,
                delivered_at=(
                    ordered_at + timedelta(days=3)
                    if status in (OrderStatus.DELIVERED, OrderStatus.RETURNED) else None
                ),
                cancelled_at=ordered_at + timedelta(hours=6) if status is OrderStatus.CANCELLED else None,
            )
            session.add(order)
            session.flush()
            counts["orders"] += 1
        orders[number] = order

    session.flush()  # new products must be queryable
    products = {p.product_name: p for p in session.scalars(select(Product))}
    for number, lines in ORDER_ITEMS.items():
        order = orders[number]
        if session.scalar(select(OrderItem.id).where(OrderItem.order_id == order.id).limit(1)) is not None:
            continue
        for name, quantity in lines:
            product = products[name]
            session.add(OrderItem(
                order_id=order.id, product_id=product.id, product_name=name,
                quantity=quantity, unit_price=product.price,
            ))
            counts["order_items"] += 1

    for reference, order_number, method, status, amount, days_ago in PAYMENTS:
        if session.scalar(select(Payment.id).where(Payment.payment_reference == reference)) is None:
            paid = status is not PaymentStatus.PENDING
            session.add(Payment(
                order_id=orders[order_number].id, payment_reference=reference, payment_method=method,
                payment_status=status, amount=Decimal(amount), currency="INR",
                transaction_date=(now - timedelta(days=days_ago)) if paid else None,
            ))
            counts["payments"] += 1

    for number, cust_idx, subject, description, category, priority, status, assigned, notes in TICKETS:
        if session.scalar(select(SupportTicket.id).where(SupportTicket.ticket_number == number)) is None:
            closed = status in (TicketStatus.RESOLVED, TicketStatus.CLOSED)
            session.add(SupportTicket(
                customer_id=customers[cust_idx].id, ticket_number=number, subject=subject,
                description=description, category=category, priority=priority, status=status,
                assigned_agent_id=agent.id if assigned else None, resolution_notes=notes,
                resolved_at=now if closed else None,
            ))
            counts["support_tickets"] += 1

    for cust_idx, title, status, messages in CONVERSATIONS:
        customer = customers[cust_idx]
        exists = session.scalar(
            select(Conversation.id).where(
                Conversation.customer_id == customer.id, Conversation.conversation_title == title
            )
        )
        if exists is not None:
            continue
        conversation = Conversation(customer_id=customer.id, conversation_title=title, conversation_status=status)
        session.add(conversation)
        session.flush()
        counts["conversations"] += 1
        for offset, (sender, agent_name, content, meta) in enumerate(messages):
            session.add(Message(
                conversation_id=conversation.id, sender_type=sender, message_content=content,
                agent_name=agent_name, meta=meta,
                created_at=now + timedelta(seconds=offset),  # deterministic ordering inside a chat
            ))
            counts["messages"] += 1

    session.flush()
    logger.info("Seed complete: %s", counts)
    return counts
