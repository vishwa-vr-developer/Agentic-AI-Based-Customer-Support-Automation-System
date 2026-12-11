"""Refund eligibility, duplicate prevention, approval, lifecycle and transactions."""

from __future__ import annotations

import itertools
import threading
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import Engine, delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.authorization import Actor
from app.core.business_rules import REFUND_TRANSITIONS
from app.core.exceptions import AuthorizationError, InvalidInputError, InvalidTransitionError
from app.models import (
    ActorType,
    AuditLog,
    Customer,
    Order,
    OrderItem,
    OrderStatus,
    Payment,
    PaymentStatus,
    Product,
    Refund,
    RefundReason,
    RefundStatus,
    User,
)
from app.repositories import refund_repository
from app.services import refund_service
from app.tools.base import ToolStatus
from app.tools.toolkit import SupportTools
from tests.fixtures.business_fakes import Shop, add_order, rules
from tests.fixtures.helpers import make_customer

_keys = itertools.count(1)


def key() -> str:
    return f"test-{uuid.uuid4().hex}-{next(_keys)}"


def request(shop: Shop, order: Order, tools: SupportTools | None = None, **options):
    options.setdefault("reason_code", RefundReason.DEFECTIVE_ITEM)
    options.setdefault("idempotency_key", key())
    return (tools or shop.tools).refunds.request_refund(shop.me, order.order_number, **options)


def check(shop: Shop, order: Order, reason: RefundReason = RefundReason.DEFECTIVE_ITEM, **options):
    result = shop.tools.refunds.check_eligibility(shop.me, order.order_number, reason_code=reason, **options)
    assert result.ok, result.message
    return result.data


def codes(report: dict) -> set[str]:
    return {f["code"] for f in report["blockers"] + report["review_reasons"]}


# ---------------------------------------------------------------- eligibility
def test_delivered_order_within_the_window_is_eligible_but_not_auto_approved(shop: Shop):
    report = check(shop, shop.order(delivered_days_ago=5))
    assert report["eligibility"] == "ELIGIBLE" and report["amount"] == "100.00"
    assert report["auto_approvable"] is False  # the default limit is zero
    assert not shop.query(Refund)  # checking creates nothing


@pytest.mark.parametrize(
    ("fields", "reason", "expected"),
    [
        ({"delivered_days_ago": 45}, RefundReason.DEFECTIVE_ITEM, "OUTSIDE_WINDOW"),
        ({"delivered_days_ago": 15}, RefundReason.CHANGED_MIND, "OUTSIDE_WINDOW"),
        ({"delivered_days_ago": None}, RefundReason.DEFECTIVE_ITEM, "DELIVERY_DATE_UNKNOWN"),
        ({}, RefundReason.NOT_DELIVERED, "CONFLICTING_INFORMATION"),
        ({}, RefundReason.UNSPECIFIED, "REASON_MISSING"),
        ({}, RefundReason.OTHER, "REASON_NOT_COVERED"),
        ({"status": OrderStatus.SHIPPED}, RefundReason.CHANGED_MIND, "ORDER_NOT_COMPLETE"),
        ({"status": OrderStatus.CANCELLED, "tracking_number": "TRK-9"}, RefundReason.ORDER_CANCELLED,
         "CANCELLED_AFTER_DISPATCH"),
        ({}, RefundReason.DUPLICATE_CHARGE, "DUPLICATE_CHARGE_CHECK"),
        ({"payments": (PaymentStatus.PENDING,)}, RefundReason.DEFECTIVE_ITEM, "PAYMENT_NOT_CONFIRMED"),
    ],
)
def test_cases_outside_the_rules_need_a_human(shop: Shop, fields, reason, expected):
    report = check(shop, shop.order(**fields), reason)
    assert report["eligibility"] == "REVIEW_REQUIRED"
    assert expected in codes(report) and report["auto_approvable"] is False


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"payments": (PaymentStatus.FAILED,)}, "NO_CONFIRMED_PAYMENT"),
        ({"payments": ()}, "NO_CONFIRMED_PAYMENT"),
        ({"payments": (PaymentStatus.REFUNDED,)}, "ALREADY_REFUNDED"),
    ],
)
def test_nothing_to_refund_is_not_eligible(shop: Shop, fields, expected):
    order = shop.order(**fields)
    result = request(shop, order)
    assert result.data["eligibility"] == "NOT_ELIGIBLE" and expected in codes(result.data)
    assert result.data["refund"] is None and not shop.query(Refund)
    assert shop.query(AuditLog, entity_id=order.id, action="refund.request_refused")


@pytest.mark.parametrize("amount", ["0", "-5", "100.01", "10.005"])
def test_invalid_amounts_are_refused(shop: Shop, amount):
    result = request(shop, shop.order(), amount=Decimal(amount))
    assert "INVALID_AMOUNT" in codes(result.data) and result.data["refund"] is None


def test_partial_amount_is_allowed(shop: Shop):
    assert request(shop, shop.order(), amount=Decimal("40.50")).data["refund"]["amount"] == "40.50"


def test_ownership_is_verified_before_anything(shop: Shop):
    order = shop.order()
    for result in (
        shop.tools.refunds.check_eligibility(shop.stranger, order.order_number),
        shop.tools.refunds.request_refund(shop.stranger, order.order_number, idempotency_key=key()),
        shop.tools.refunds.list_refunds(shop.me, shop.customer.id, order_number="ORD-0000-0000"),
    ):
        assert result.status is ToolStatus.NOT_FOUND
    assert shop.tools.refunds.list_refunds(shop.stranger, shop.customer.id).status is ToolStatus.DENIED
    assert not shop.query(Refund)


# ----------------------------------------------------- requests and duplicates
def test_request_waits_for_approval_and_records_references(shop: Shop):
    order = shop.order()
    data = request(shop, order, reason_text="It will not switch on", policy_sources=["Refund Policy"]).data
    assert data["created"] and data["refund"]["status"] == "PENDING_APPROVAL"
    assert data["refund"]["money_returned"] is False
    stored = shop.query(Refund)[0]
    assert stored.reason_text == "It will not switch on"
    assert stored.evaluation["policy_sources"] == ["Refund Policy"]
    assert stored.order_id == order.id and stored.customer_id == shop.customer.id
    actions = [a.action for a in shop.query(AuditLog, entity_id=stored.id)]
    assert sorted(actions) == ["refund.requested", "refund.status_changed"]


def test_duplicate_requests_are_prevented(shop: Shop):
    order = shop.order()
    first_key = key()
    first = request(shop, order, idempotency_key=first_key).data
    replay = request(shop, order, idempotency_key=first_key).data
    assert replay["created"] is False
    assert replay["refund"]["refund_number"] == first["refund"]["refund_number"]

    second = request(shop, order).data
    assert second["refund"] is None and "REFUND_ALREADY_OPEN" in codes(second)
    assert len(shop.query(Refund)) == 1
    other = shop.order()
    assert request(shop, other, idempotency_key=first_key).status is ToolStatus.CONFLICT


def test_the_database_itself_allows_one_open_refund_per_order(shop: Shop):
    order = shop.order()
    request(shop, order)
    stored = shop.query(Refund)[0]
    with shop.factory() as session, pytest.raises(IntegrityError):
        session.add(Refund(
            refund_number="RFD-DUP", order_id=order.id, payment_id=stored.payment_id,
            customer_id=stored.customer_id, amount=Decimal("1.00"), currency="INR",
            reason_code=RefundReason.OTHER, idempotency_key=key(),
        ))
        session.flush()


def test_repeated_requests_and_rejections_are_flagged(shop: Shop):
    order = shop.order()
    number = request(shop, order).data["refund"]["refund_number"]
    assert shop.tools.refunds.change_status(shop.staff, number, "REJECTED", "no fault found").ok
    assert "PREVIOUSLY_REJECTED" in codes(check(shop, order))
    for _ in range(2):
        request(shop, shop.order())
    assert "FREQUENT_REFUNDS" in codes(check(shop, shop.order()))


# -------------------------------------------------------------- auto approval
def cancelled_order(shop: Shop, **fields) -> Order:
    return shop.order(status=OrderStatus.CANCELLED, **fields)


@pytest.mark.parametrize(
    ("overrides", "sources", "status"),
    [
        ({"refund_auto_approval_limit": "500"}, ["Refund Policy"], "APPROVED"),
        ({"refund_auto_approval_limit": "99.99"}, ["Refund Policy"], "PENDING_APPROVAL"),  # above the limit
        ({"refund_auto_approval_limit": "500"}, [], "PENDING_APPROVAL"),  # no policy text
        ({"refund_auto_approval_limit": "500", "refund_auto_approval_currency": "USD"}, ["P"],
         "PENDING_APPROVAL"),
        ({}, ["Refund Policy"], "PENDING_APPROVAL"),  # default: automatic approval is off
    ],
)
def test_automatic_approval_follows_the_configured_rules_exactly(shop: Shop, overrides, sources, status):
    result = request(
        shop, cancelled_order(shop), shop.with_rules(**overrides),
        reason_code=RefundReason.UNSPECIFIED, policy_sources=sources,
    )
    refund = result.data["refund"]
    assert refund["status"] == status and refund["reason_code"] == "ORDER_CANCELLED"
    assert refund["money_returned"] is False
    if status == "APPROVED":
        stored = shop.query(Refund)[0]
        assert stored.decided_at is not None and stored.decided_by_id is None
        assert shop.query(Payment, id=stored.payment_id)[0].payment_status is PaymentStatus.COMPLETED


def test_a_defect_claim_is_never_auto_approved_by_default(shop: Shop):
    tools = shop.with_rules(refund_auto_approval_limit="500")
    data = request(shop, shop.order(), tools, policy_sources=["P"]).data
    assert data["refund"]["status"] == "PENDING_APPROVAL"


# ------------------------------------------------------------------ lifecycle
def test_staff_approval_workflow_and_completion_rules(shop: Shop):
    number = request(shop, shop.order()).data["refund"]["refund_number"]
    refunds = shop.tools.refunds
    assert refunds.change_status(shop.me, number, "APPROVED").status is ToolStatus.DENIED
    approved = refunds.change_status(shop.staff, number, "APPROVED", "checked")
    assert approved.data["status"] == "APPROVED" and approved.data["decision_notes"] == "checked"
    assert shop.query(Refund)[0].decided_by_id == shop.agent.id
    assert refunds.change_status(shop.staff, number, "PROCESSING").ok
    # No payment provider exists, so nobody can claim the money moved.
    assert refunds.change_status(shop.staff, number, "COMPLETED").status is ToolStatus.DENIED
    assert shop.query(Refund)[0].status is RefundStatus.PROCESSING


@pytest.mark.parametrize(
    ("path", "illegal"),
    [
        ((), "PROCESSING"),
        ((), "REQUESTED"),
        (("APPROVED",), "REJECTED"),
        (("APPROVED",), "PENDING_APPROVAL"),
        (("REJECTED",), "APPROVED"),
        (("APPROVED", "PROCESSING"), "APPROVED"),
    ],
)
def test_invalid_refund_transitions_are_refused(shop: Shop, path, illegal):
    number = request(shop, shop.order()).data["refund"]["refund_number"]
    for status in path:
        assert shop.tools.refunds.change_status(shop.staff, number, status).ok
    before = shop.query(Refund)[0].status
    assert shop.tools.refunds.change_status(shop.staff, number, illegal).status is ToolStatus.CONFLICT
    assert shop.query(Refund)[0].status is before


def test_only_a_provider_confirmation_completes_a_refund(shop: Shop):
    order = shop.order()
    number = request(shop, order).data["refund"]["refund_number"]
    shop.tools.refunds.change_status(shop.staff, number, "APPROVED")
    shop.tools.refunds.change_status(shop.staff, number, "PROCESSING")
    provider = Actor(ActorType.PAYMENT_PROVIDER)  # stands in for a future integration
    with shop.factory() as session:
        refund = refund_repository.get(session, refund_number=number)
        with pytest.raises(InvalidInputError):
            refund_service.transition(session, provider, refund, RefundStatus.COMPLETED)
        with pytest.raises(AuthorizationError):
            refund_service.transition(session, shop.staff, refund, RefundStatus.FAILED)
        refund_service.transition(session, provider, refund, RefundStatus.COMPLETED, provider_reference="GW-1")
        session.commit()
    assert shop.query(Payment, order_id=order.id)[0].payment_status is PaymentStatus.REFUNDED
    assert shop.tools.refunds.get_refund(shop.me, number).data["money_returned"] is True
    assert "ALREADY_REFUNDED" in codes(check(shop, order))
    with shop.factory() as session, pytest.raises(InvalidTransitionError):
        refund = refund_repository.get(session, refund_number=number)
        refund_service.transition(session, provider, refund, RefundStatus.FAILED)


def test_transition_table_has_no_way_out_of_terminal_states():
    assert REFUND_TRANSITIONS[RefundStatus.COMPLETED] == REFUND_TRANSITIONS[RefundStatus.REJECTED] == set()
    assert set(REFUND_TRANSITIONS) == set(RefundStatus)


def test_customer_view_hides_internal_evaluation(shop: Shop):
    number = request(shop, shop.order(delivered_days_ago=99)).data["refund"]["refund_number"]
    assert "evaluation" not in shop.tools.refunds.get_refund(shop.me, number).data
    assert shop.tools.refunds.get_refund(shop.staff, number).data["evaluation"]["review_reasons"]
    assert shop.tools.refunds.get_refund(shop.stranger, number).status is ToolStatus.NOT_FOUND


# --------------------------------------------------------------- transactions
def test_a_failure_rolls_the_whole_request_back(shop: Shop, monkeypatch):
    order = shop.order()

    def explode(*args, **kwargs):
        raise RuntimeError("audit store down")

    monkeypatch.setattr(refund_service, "_apply", explode)  # fails after the insert
    result = request(shop, order)
    assert result.status is ToolStatus.ERROR and "audit store" not in result.message
    assert not shop.query(Refund)
    assert not shop.query(AuditLog, action="refund.requested")
    monkeypatch.undo()
    assert request(shop, order).data["created"] is True


def test_concurrent_requests_create_one_refund(migrated_engine: Engine):
    """Real committed rows and two connections; everything created is deleted again."""

    def factory() -> Session:
        return Session(migrated_engine, autoflush=False, expire_on_commit=False)

    with factory() as session:
        customer = make_customer(session)
        order = add_order(session, customer)
        session.commit()
        product_ids = list(session.scalars(select(OrderItem.product_id).where(OrderItem.order_id == order.id)))
    tools = SupportTools.create(factory, rules())
    barrier, results = threading.Barrier(2), []

    def submit() -> None:
        barrier.wait()
        results.append(tools.refunds.request_refund(
            Actor.customer(customer.id), order.order_number,
            reason_code=RefundReason.DEFECTIVE_ITEM, idempotency_key=key(),
        ))

    try:
        threads = [threading.Thread(target=submit) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        assert [r.status for r in results] == [ToolStatus.OK, ToolStatus.OK]
        assert sorted(r.data["created"] for r in results) == [False, True]
        with factory() as session:
            assert len(list(session.scalars(select(Refund).where(Refund.order_id == order.id)))) == 1
    finally:
        with factory() as session:
            refund_ids = list(session.scalars(select(Refund.id).where(Refund.order_id == order.id)))
            session.execute(delete(AuditLog).where(AuditLog.entity_id.in_([*refund_ids, order.id])))
            session.execute(delete(Refund).where(Refund.order_id == order.id))
            session.execute(delete(Payment).where(Payment.order_id == order.id))
            session.execute(delete(OrderItem).where(OrderItem.order_id == order.id))
            session.execute(delete(Order).where(Order.id == order.id))
            session.execute(delete(Customer).where(Customer.id == customer.id))
            session.execute(delete(User).where(User.id == customer.user_id))
            session.execute(delete(Product).where(
                Product.id.in_(product_ids), ~Product.id.in_(select(OrderItem.product_id))
            ))
            session.commit()
