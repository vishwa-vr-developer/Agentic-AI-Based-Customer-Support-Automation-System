"""Customer, order and payment tools: lookups, ownership, masking and errors."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.exc import OperationalError

from app.core.authorization import Actor
from app.models import AuditLog, Order, OrderStatus, Payment, PaymentStatus, User
from app.tools.base import ToolStatus
from app.tools.toolkit import SupportTools
from tests.fixtures.business_fakes import Shop, rules


def email_of(shop: Shop) -> str:
    return shop.query(User, id=shop.customer.user_id)[0].email


# ------------------------------------------------------------------ customers
def test_customer_lookup_by_id_and_email_is_masked(shop: Shop):
    profile = shop.tools.customers.get_profile(shop.me, shop.customer.id)
    assert profile.ok and profile.data["full_name"] == "Test User"
    assert "***" in profile.data["email"]
    assert not {"hashed_password", "address"} & set(profile.data)

    by_email = shop.tools.customers.find_by_email(shop.me, email_of(shop).upper())
    assert by_email.data["customer_id"] == str(shop.customer.id)
    assert shop.tools.customers.find_by_email(shop.staff, email_of(shop)).data["email"] == email_of(shop)


def test_a_customer_cannot_read_another_customers_records(shop: Shop):
    customers, orders = shop.tools.customers, shop.tools.orders
    for result in (
        customers.get_profile(shop.stranger, shop.customer.id),
        customers.find_by_email(shop.stranger, email_of(shop)),
        customers.get_account_status(shop.stranger, shop.customer.id),
        customers.get_order_history(shop.stranger, shop.customer.id),
        customers.get_ticket_history(shop.stranger, shop.customer.id),
        orders.list_orders(shop.stranger, shop.customer.id),
        shop.tools.payments.list_payments(shop.stranger, shop.customer.id),
    ):
        assert result.status is ToolStatus.DENIED and result.data is None
    assert shop.query(AuditLog, action="access.denied")


def test_forged_staff_actor_is_checked_against_the_database(shop: Shop):
    forged = Actor.staff(shop.customer.user_id)  # a customer's user id claiming to be staff
    assert shop.tools.customers.get_profile(forged, shop.customer.id).status is ToolStatus.DENIED
    unknown = Actor.staff(uuid.uuid4())
    assert shop.tools.customers.get_profile(unknown, shop.customer.id).status is ToolStatus.DENIED


def test_missing_and_invalid_input_are_reported(shop: Shop):
    assert shop.tools.customers.get_profile(shop.staff, uuid.uuid4()).status is ToolStatus.NOT_FOUND
    assert shop.tools.customers.get_profile(shop.me, "not-a-uuid").status is ToolStatus.INVALID_INPUT
    assert shop.tools.customers.find_by_email(shop.staff, "nope").status is ToolStatus.INVALID_INPUT
    assert shop.tools.customers.get_order_history(shop.me, shop.customer.id, limit=10_000).status \
        is ToolStatus.INVALID_INPUT
    assert shop.tools.orders.get_order(shop.me).status is ToolStatus.INVALID_INPUT
    assert shop.tools.orders.get_order(shop.me, order_number="'; DROP TABLE orders; --").status \
        is ToolStatus.INVALID_INPUT


# --------------------------------------------------------------------- orders
def test_order_retrieval_by_number_and_id(shop: Shop):
    order = shop.order(tracking_number="TRK-1", estimated_delivery=date(2020, 1, 1))
    found = shop.tools.orders.get_order(shop.me, order_number=order.order_number.lower())
    assert found.data["status"] == "DELIVERED" and found.data["currency"] == "INR"
    assert found.data["items"][0]["quantity"] == 1
    assert "shipping_address" not in found.data
    assert shop.tools.orders.get_status(shop.me, order_id=order.id).data["delivery_state"] == "DELIVERED"
    assert shop.tools.orders.get_items(shop.me, order_id=order.id).data[0]["unit_price"] == "100.00"
    shipping = shop.tools.orders.get_shipping(shop.me, order_number=order.order_number).data
    assert shipping["tracking_number"] == "TRK-1" and "Secret Street" in shipping["shipping_address"]


def test_someone_elses_order_looks_like_a_missing_order(shop: Shop):
    order = shop.order()
    theirs = shop.tools.orders.get_order(shop.stranger, order_number=order.order_number)
    missing = shop.tools.orders.get_order(shop.stranger, order_number="ORD-0000-0000")
    assert theirs.status is missing.status is ToolStatus.NOT_FOUND
    assert theirs.message == missing.message and theirs.data is None


def test_delivery_states_come_from_stored_dates_only(shop: Shop):
    late = shop.order(status=OrderStatus.SHIPPED, estimated_delivery=date.today() - timedelta(days=3))
    unknown = shop.order(status=OrderStatus.SHIPPED)
    pending = shop.order(status=OrderStatus.PROCESSING)
    cancelled = shop.order(status=OrderStatus.CANCELLED, estimated_delivery=date.today())

    def state(order: Order) -> dict:
        return shop.tools.orders.get_shipping(shop.me, order_id=order.id).data

    assert state(late)["delivery_state"] == "DELAYED"
    assert state(unknown)["delivery_state"] == "IN_TRANSIT" and state(unknown)["estimated_delivery"] is None
    assert state(pending)["delivery_state"] == "PENDING" and state(pending)["tracking_number"] is None
    assert state(cancelled)["delivery_state"] == "CANCELLED" and state(cancelled)["estimated_delivery"] is None
    delayed = shop.tools.orders.list_orders(shop.me, shop.customer.id, delivery_state="DELAYED")
    assert [o["order_number"] for o in delayed.data] == [late.order_number]


def test_only_staff_change_order_status_along_allowed_steps(shop: Shop):
    order = shop.order(status=OrderStatus.SHIPPED)
    orders = shop.tools.orders
    assert orders.update_status(shop.me, "DELIVERED", order_id=order.id).status is ToolStatus.DENIED
    assert orders.update_status(shop.staff, "PENDING", order_id=order.id).status is ToolStatus.CONFLICT
    assert orders.update_status(shop.staff, "DELIVERED", order_id=order.id).ok
    stored = shop.query(Order, id=order.id)[0]
    assert stored.delivered_at is not None and stored.order_status is OrderStatus.DELIVERED
    assert shop.query(AuditLog, entity_id=order.id, action="order.status_changed")


# ------------------------------------------------------------------- payments
@pytest.mark.parametrize(
    ("status", "outcome"),
    [
        (PaymentStatus.COMPLETED, "SUCCESSFUL"),
        (PaymentStatus.PENDING, "PENDING"),
        (PaymentStatus.FAILED, "FAILED"),
        (PaymentStatus.REFUNDED, "REFUNDED"),
    ],
)
def test_payment_status_is_exactly_what_is_stored(shop: Shop, status, outcome):
    order = shop.order(payments=(status,))
    result = shop.tools.payments.get_for_order(shop.me, order_number=order.order_number)
    payment = result.data["payments"][0]
    assert payment["status"] == status.value and payment["outcome"] == outcome
    assert payment["amount"] == "100.00" and payment["transaction_reference"].startswith("PAY-")


def test_payment_lookup_is_scoped_and_audited(shop: Shop):
    order = shop.order()
    stored = shop.query(Payment, order_id=order.id)[0]
    mine = shop.tools.payments.get_payment(shop.me, reference=stored.payment_reference)
    assert mine.ok and mine.data["payments"][0]["order_number"] == order.order_number
    assert shop.tools.payments.get_payment(shop.me, payment_id=stored.id).ok
    assert shop.tools.payments.get_payment(shop.stranger, payment_id=stored.id).status is ToolStatus.NOT_FOUND
    assert len(shop.query(AuditLog, entity_id=stored.id, action="payment.viewed")) == 2


def test_payment_data_is_masked_and_card_numbers_are_refused(shop: Shop):
    order = shop.order(payments=())
    with shop.factory() as session:
        session.add(Payment(order_id=order.id, payment_reference="PAY-MASK-1", amount=Decimal("100.00"),
                            payment_method="UPI someone@bank 9876543210", currency="INR"))
        session.commit()
    method = shop.tools.payments.get_payment(shop.me, reference="PAY-MASK-1").data["payments"][0]["method"]
    assert "someone@" not in method and "9876543210" not in method and "3210" in method
    with pytest.raises(ValueError):
        Payment(payment_method="CARD 4111 1111 1111 1111")
    with pytest.raises(ValueError):
        Payment(payment_reference="4111111111111111")


def test_payment_risk_flags(shop: Shop):
    duplicated = shop.order(payments=(PaymentStatus.COMPLETED, PaymentStatus.COMPLETED))
    failing = shop.order(payments=(PaymentStatus.FAILED,) * 3)
    fine = shop.order(payments=(PaymentStatus.FAILED, PaymentStatus.COMPLETED))

    def flags(order: Order) -> list[str]:
        return shop.tools.payments.get_for_order(shop.me, order_id=order.id).data["risk_flags"]

    assert flags(duplicated) == ["POSSIBLE_DUPLICATE_CHARGE"]
    assert flags(failing) == ["REPEATED_PAYMENT_FAILURES"]
    assert flags(fine) == []


# --------------------------------------------------------------------- errors
def test_database_failures_become_safe_results():
    def broken():
        raise OperationalError("SELECT secret", {}, Exception("password=hunter2 host=10.0.0.1"))

    tools = SupportTools.create(broken, rules())
    result = tools.orders.get_order(Actor.customer(uuid.uuid4()), order_number="ORD-1")
    assert result.status is ToolStatus.ERROR and result.data is None
    assert "hunter2" not in result.message and "SELECT" not in result.message


def test_account_status(shop: Shop):
    status = shop.tools.customers.get_account_status(shop.me, shop.customer.id).data
    assert status["account_active"] is True and status["email_verified"] is False
