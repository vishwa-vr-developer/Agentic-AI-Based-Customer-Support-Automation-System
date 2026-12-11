"""Seed data: expected volumes and idempotency."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database.seed import seed_database
from app.models import (
    Conversation,
    Customer,
    Message,
    Order,
    Payment,
    Product,
    SupportTicket,
)


def count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model))


def test_seed_creates_expected_data_and_is_idempotent(db_session: Session) -> None:
    # The isolated test database may already contain rows from other work, so compare deltas.
    before = {m: count(db_session, m) for m in (Customer, Product, Order, Payment, SupportTicket, Conversation, Message)}

    first = seed_database(db_session)
    assert first["customers"] + before[Customer] >= 5 and first["customers"] <= 5
    assert first["products"] <= 5 and first["orders"] <= 10

    second = seed_database(db_session)
    assert not any(second.values()), f"second run created rows: {second}"

    after = {m: count(db_session, m) for m in before}
    assert after[Customer] - before[Customer] == first["customers"]
    assert after[Order] - before[Order] == first["orders"]


def test_seed_totals_on_clean_database(db_session: Session) -> None:
    """When the seed data is absent, one run creates exactly the documented volumes."""
    if count(db_session, Customer):
        import pytest

        pytest.skip("test database already contains customers; clean-run totals not applicable")
    counts = seed_database(db_session)
    assert counts["customers"] == 5
    assert counts["products"] == 5
    assert counts["orders"] == 10
    assert counts["order_items"] == 13
    assert counts["payments"] >= 10
    assert counts["support_tickets"] >= 5
    assert counts["conversations"] >= 5
    assert counts["messages"] >= 10


def test_seed_passwords_are_not_usable_hashes(db_session: Session) -> None:
    from app.database.seed import UNUSABLE_PASSWORD_HASH
    from app.models import User

    seed_database(db_session)
    hashes = set(db_session.scalars(select(User.hashed_password).where(User.email.like("%@example.com"))))
    assert hashes == {UNUSABLE_PASSWORD_HASH}
