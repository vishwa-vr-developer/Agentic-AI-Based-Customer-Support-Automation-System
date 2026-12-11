"""Factory helpers and controlled synthetic vectors for the database tests.

The vectors are deliberately simple geometry (basis vectors and mixtures of them) so
expected cosine/L2/inner-product results can be computed by hand. They are NOT embeddings.
"""

from __future__ import annotations

import hashlib
import itertools
import math
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models import (
    Conversation,
    Customer,
    DocumentChunk,
    IngestionStatus,
    KnowledgeDocument,
    Order,
    Payment,
    SupportTicket,
    User,
    UserRole,
)
from app.models.document_chunk import EMBEDDING_DIMENSION

_counter = itertools.count(1)


def unique(prefix: str) -> str:
    return f"{prefix}-{next(_counter)}-{id(object()) % 100000}"


def basis(i: int) -> list[float]:
    """Unit vector with a 1.0 at position ``i``."""
    v = [0.0] * EMBEDDING_DIMENSION
    v[i] = 1.0
    return v


def mix(weights: dict[int, float]) -> list[float]:
    """Vector with the given non-zero components, normalised to unit length."""
    v = [0.0] * EMBEDDING_DIMENSION
    for index, weight in weights.items():
        v[index] = weight
    norm = math.sqrt(sum(x * x for x in v))
    return [x / norm for x in v]


def make_user(session: Session, role: UserRole = UserRole.CUSTOMER, email: str | None = None) -> User:
    user = User(
        email=email or f"{unique('user')}@example.com",
        hashed_password="!test-not-a-real-hash",
        full_name="Test User",
        role=role,
    )
    session.add(user)
    session.flush()
    return user


def make_customer(session: Session) -> Customer:
    user = make_user(session)
    customer = Customer(user_id=user.id, city="Testville", country="Testland")
    session.add(customer)
    session.flush()
    return customer


def make_order(session: Session, customer: Customer, total: str = "100.00") -> Order:
    order = Order(
        customer_id=customer.id,
        order_number=unique("ORD"),
        total_amount=Decimal(total),
        shipping_address="1 Test Street",
    )
    session.add(order)
    session.flush()
    return order


def make_payment(session: Session, order: Order, amount: str = "100.00") -> Payment:
    payment = Payment(
        order_id=order.id,
        payment_reference=unique("PAY"),
        payment_method="UPI",
        amount=Decimal(amount),
        currency="INR",
    )
    session.add(payment)
    session.flush()
    return payment


def make_ticket(session: Session, customer: Customer) -> SupportTicket:
    ticket = SupportTicket(
        customer_id=customer.id,
        ticket_number=unique("TCK"),
        subject="Subject",
        description="Description",
        category="OTHER",
    )
    session.add(ticket)
    session.flush()
    return ticket


def make_conversation(session: Session, customer: Customer) -> Conversation:
    conversation = Conversation(customer_id=customer.id, conversation_title="Test chat")
    session.add(conversation)
    session.flush()
    return conversation


def make_document(
    session: Session,
    uploader: User | None = None,
    status: IngestionStatus = IngestionStatus.COMPLETED,
) -> KnowledgeDocument:
    uploader = uploader or make_user(session, UserRole.ADMIN)
    name = unique("doc")
    document = KnowledgeDocument(
        document_name=name,
        original_filename=f"{name}.pdf",
        file_type="pdf",
        file_hash=hashlib.sha256(name.encode()).hexdigest(),
        storage_path=f"knowledge_base/{name}.pdf",
        ingestion_status=status,
        uploaded_by=uploader.id,
    )
    session.add(document)
    session.flush()
    return document


def add_chunk(
    session: Session,
    document: KnowledgeDocument,
    index: int,
    embedding: list[float],
    content: str | None = None,
) -> DocumentChunk:
    chunk = DocumentChunk(
        document_id=document.id,
        chunk_index=index,
        chunk_content=content or f"chunk {index}",
        embedding=embedding,
        meta={"page": index + 1},
    )
    session.add(chunk)
    session.flush()
    return chunk
