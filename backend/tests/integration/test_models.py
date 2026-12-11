"""CRUD, relationships and constraints of the 12 tables (rolled back after each test)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session, selectinload

from app.models import (
    AgentExecutionLog,
    Conversation,
    Customer,
    DocumentChunk,
    EscalationRequest,
    EscalationStatus,
    ExecutionStatus,
    KnowledgeDocument,
    Message,
    Order,
    OrderStatus,
    Payment,
    PaymentStatus,
    Product,
    SenderType,
    SupportTicket,
    TicketStatus,
    User,
    UserRole,
)
from tests.fixtures.helpers import (
    add_chunk,
    basis,
    make_conversation,
    make_customer,
    make_document,
    make_order,
    make_payment,
    make_ticket,
    make_user,
    unique,
)


# ------------------------------------------------------------------ CRUD
def test_insert_and_read_user_with_defaults(db_session: Session) -> None:
    user = make_user(db_session)
    db_session.expire_all()
    loaded = db_session.get(User, user.id)
    assert loaded is not None
    assert loaded.role is UserRole.CUSTOMER
    assert loaded.is_active is True and loaded.is_verified is False
    assert loaded.created_at is not None and loaded.updated_at is not None


def test_update_refreshes_updated_at(db_session: Session) -> None:
    user = make_user(db_session)
    before = user.updated_at
    user.full_name = "Renamed"
    db_session.flush()
    db_session.refresh(user)
    assert user.full_name == "Renamed"
    assert user.updated_at >= before


def test_product_crud(db_session: Session) -> None:
    product = Product(product_name="Test Widget", price=Decimal("19.99"), stock_quantity=5)
    db_session.add(product)
    db_session.flush()
    assert db_session.scalar(select(Product).where(Product.product_name == "Test Widget")).price == Decimal("19.99")
    product.stock_quantity = 4
    db_session.flush()
    db_session.delete(product)
    db_session.flush()
    assert db_session.get(Product, product.id) is None


def test_delete_message_is_allowed(db_session: Session) -> None:
    conversation = make_conversation(db_session, make_customer(db_session))
    message = Message(conversation_id=conversation.id, sender_type=SenderType.CUSTOMER, message_content="hi")
    db_session.add(message)
    db_session.flush()
    db_session.delete(message)
    db_session.flush()
    assert db_session.get(Message, message.id) is None


# ------------------------------------------------------------ relationships
def test_user_customer_one_to_one(db_session: Session) -> None:
    customer = make_customer(db_session)
    db_session.expire_all()
    user = db_session.get(User, customer.user_id)
    assert user is not None and user.customer is not None and user.customer.id == customer.id
    assert customer.user.id == user.id


def test_customer_has_many_orders_tickets_conversations_escalations(db_session: Session) -> None:
    customer = make_customer(db_session)
    make_order(db_session, customer), make_order(db_session, customer)
    ticket = make_ticket(db_session, customer)
    make_conversation(db_session, customer)
    db_session.add(EscalationRequest(customer_id=customer.id, ticket_id=ticket.id, reason="needs human"))
    db_session.flush()
    db_session.expire_all()

    loaded = db_session.scalars(
        select(Customer)
        .where(Customer.id == customer.id)
        .options(
            selectinload(Customer.orders),
            selectinload(Customer.support_tickets),
            selectinload(Customer.conversations),
            selectinload(Customer.escalation_requests),
        )
    ).one()
    assert len(loaded.orders) == 2
    assert len(loaded.support_tickets) == 1
    assert len(loaded.conversations) == 1
    assert len(loaded.escalation_requests) == 1
    assert loaded.escalation_requests[0].ticket.id == ticket.id


def test_order_has_many_payments(db_session: Session) -> None:
    order = make_order(db_session, make_customer(db_session))
    make_payment(db_session, order, "40.00")
    make_payment(db_session, order, "60.00")
    db_session.expire_all()
    loaded = db_session.get(Order, order.id)
    assert {p.amount for p in loaded.payments} == {Decimal("40.00"), Decimal("60.00")}
    assert all(p.order.id == order.id for p in loaded.payments)


def test_conversation_has_messages_and_logs(db_session: Session) -> None:
    conversation = make_conversation(db_session, make_customer(db_session))
    db_session.add_all(
        [
            Message(conversation_id=conversation.id, sender_type=SenderType.CUSTOMER, message_content="q"),
            Message(conversation_id=conversation.id, sender_type=SenderType.AI, message_content="a",
                    agent_name="response_agent", meta={"sources": [1, 2]}),
            AgentExecutionLog(conversation_id=conversation.id, agent_name="supervisor",
                              execution_status=ExecutionStatus.SUCCESS, execution_time_ms=12, meta={"route": "order"}),
        ]
    )
    db_session.flush()
    db_session.expire_all()
    loaded = db_session.get(Conversation, conversation.id)
    assert [m.sender_type for m in loaded.messages] == [SenderType.CUSTOMER, SenderType.AI]
    assert loaded.messages[1].meta == {"sources": [1, 2]}  # JSONB round trip
    assert loaded.execution_logs[0].meta == {"route": "order"}


def test_document_has_many_chunks_and_cascades_on_delete(db_session: Session) -> None:
    document = make_document(db_session)
    add_chunk(db_session, document, 0, basis(0))
    add_chunk(db_session, document, 1, basis(1))
    db_session.expire_all()
    assert [c.chunk_index for c in db_session.get(KnowledgeDocument, document.id).chunks] == [0, 1]

    db_session.delete(db_session.get(KnowledgeDocument, document.id))
    db_session.flush()
    remaining = db_session.scalar(
        select(func.count()).select_from(DocumentChunk).where(DocumentChunk.document_id == document.id)
    )
    assert remaining == 0


def test_ticket_assignment_and_user_back_references(db_session: Session) -> None:
    agent = make_user(db_session, UserRole.SUPPORT_AGENT)
    ticket = make_ticket(db_session, make_customer(db_session))
    ticket.assigned_agent_id = agent.id
    db_session.flush()
    db_session.expire_all()
    assert [t.id for t in db_session.get(User, agent.id).assigned_tickets] == [ticket.id]


# -------------------------------------------------------------- constraints
def test_foreign_key_violation(db_session: Session) -> None:
    import uuid

    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(Order(customer_id=uuid.uuid4(), order_number=unique("ORD"),
                                 total_amount=Decimal("1"), shipping_address="x"))


def test_unique_email_constraint(db_session: Session) -> None:
    make_user(db_session, email="dupe@example.com")
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            make_user(db_session, email="dupe@example.com")


def test_email_must_be_lowercase(db_session: Session) -> None:
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            make_user(db_session, email="Mixed@Example.com")


def test_unique_order_number_and_payment_reference(db_session: Session) -> None:
    customer = make_customer(db_session)
    order = make_order(db_session, customer)
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(Order(customer_id=customer.id, order_number=order.order_number,
                                 total_amount=Decimal("1"), shipping_address="x"))
    payment = make_payment(db_session, order)
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(Payment(order_id=order.id, payment_reference=payment.payment_reference,
                                   payment_method="UPI", amount=Decimal("1")))


def test_one_customer_profile_per_user(db_session: Session) -> None:
    customer = make_customer(db_session)
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(Customer(user_id=customer.user_id))


def test_check_constraints_reject_bad_values(db_session: Session) -> None:
    customer = make_customer(db_session)
    order = make_order(db_session, customer)
    bad_rows = [
        Product(product_name="neg price", price=Decimal("-1")),
        Product(product_name="neg stock", price=Decimal("1"), stock_quantity=-1),
        Order(customer_id=customer.id, order_number=unique("ORD"), total_amount=Decimal("-5"), shipping_address="x"),
        Payment(order_id=order.id, payment_reference=unique("PAY"), payment_method="UPI", amount=Decimal("0")),
        Payment(order_id=order.id, payment_reference=unique("PAY"), payment_method="UPI",
                amount=Decimal("1"), currency="usd"),
    ]
    for row in bad_rows:
        with pytest.raises(IntegrityError):
            with db_session.begin_nested():
                db_session.add(row)


def test_resolved_ticket_requires_resolved_at(db_session: Session) -> None:
    customer = make_customer(db_session)
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(SupportTicket(customer_id=customer.id, ticket_number=unique("TCK"), subject="s",
                                         description="d", category="OTHER", status=TicketStatus.RESOLVED))
    ok = SupportTicket(customer_id=customer.id, ticket_number=unique("TCK"), subject="s", description="d",
                       category="OTHER", status=TicketStatus.RESOLVED, resolved_at=datetime.now(UTC))
    db_session.add(ok)
    db_session.flush()


def test_closed_escalation_requires_resolved_at(db_session: Session) -> None:
    customer = make_customer(db_session)
    ticket = make_ticket(db_session, customer)
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(EscalationRequest(customer_id=customer.id, ticket_id=ticket.id, reason="r",
                                             escalation_status=EscalationStatus.APPROVED))


def test_invalid_enum_value_is_rejected(db_session: Session) -> None:
    user = make_user(db_session)
    # Application level: unknown strings are rejected before reaching the database ...
    with pytest.raises((LookupError, StatementError)):
        with db_session.begin_nested():
            user.role = "SUPERHERO"  # type: ignore[assignment]
            db_session.flush()
    db_session.expire_all()
    # ... and the CHECK constraint guards raw SQL.
    from sqlalchemy import text

    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.execute(text("UPDATE users SET role = 'SUPERHERO' WHERE id = :id"), {"id": user.id})


def test_history_is_protected_from_accidental_deletion(db_session: Session) -> None:
    """Customers, orders, tickets and conversations cannot be deleted while history exists."""
    customer = make_customer(db_session)
    order = make_order(db_session, customer)
    make_payment(db_session, order)
    conversation = make_conversation(db_session, customer)
    db_session.add(Message(conversation_id=conversation.id, sender_type=SenderType.CUSTOMER, message_content="hi"))
    db_session.flush()

    for victim in (order, conversation, customer):
        with pytest.raises(IntegrityError):
            with db_session.begin_nested():
                db_session.delete(victim)


def test_status_enum_default_and_payment_status(db_session: Session) -> None:
    payment = make_payment(db_session, make_order(db_session, make_customer(db_session)))
    db_session.expire_all()
    assert db_session.get(Payment, payment.id).payment_status is PaymentStatus.PENDING
    order = db_session.get(Order, payment.order_id)
    assert order.order_status is OrderStatus.PENDING


# ------------------------------------------------------------- transactions
def test_rollback_discards_changes(db_session: Session) -> None:
    with db_session.begin_nested() as savepoint:
        user = make_user(db_session)
        user_id = user.id
        savepoint.rollback()
    assert db_session.get(User, user_id) is None


def test_savepoint_rollback_keeps_earlier_work(db_session: Session) -> None:
    kept = make_user(db_session)
    with db_session.begin_nested() as savepoint:
        make_user(db_session)
        savepoint.rollback()
    assert db_session.get(User, kept.id) is not None


def test_no_payment_credential_columns_exist(migrated_engine) -> None:  # noqa: ANN001
    from sqlalchemy import inspect

    columns = {c["name"].lower() for c in inspect(migrated_engine).get_columns("payments")}
    assert not columns & {"card_number", "cvv", "card_cvv", "pan", "expiry", "password"}
