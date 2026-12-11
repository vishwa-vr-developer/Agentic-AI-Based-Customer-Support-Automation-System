"""Refund eligibility, refund requests and their lifecycle.

Eligibility and approval are separate steps. Both follow ``BusinessRules`` and stored
records only; no language model takes part. Nothing here moves money: there is no payment
provider integration, so ``COMPLETED`` can only be set by a ``PAYMENT_PROVIDER`` actor
that does not exist yet.

Retrieved policy passages are recorded as references for the reviewer. Their text never
changes a decision.
"""

from __future__ import annotations

import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.authorization import Actor, verify_staff
from app.core.business_rules import REFUND_TRANSITIONS, BusinessRules
from app.core.exceptions import AuthorizationError, ConflictError, InvalidInputError, InvalidTransitionError
from app.core.redaction import redact
from app.models import (
    ActorType,
    EscalationRequest,
    Order,
    OrderStatus,
    Payment,
    PaymentStatus,
    Refund,
    RefundReason,
    RefundStatus,
)
from app.repositories import (
    audit_repository,
    order_repository,
    payment_repository,
    refund_repository,
    ticket_repository,
)

logger = logging.getLogger(__name__)

_PAID = (PaymentStatus.COMPLETED, PaymentStatus.PARTIALLY_REFUNDED)
CENT = Decimal("0.01")


class Eligibility(StrEnum):
    ELIGIBLE = "ELIGIBLE"  # within the configured rules
    REVIEW_REQUIRED = "REVIEW_REQUIRED"  # a human must judge it
    NOT_ELIGIBLE = "NOT_ELIGIBLE"  # nothing can be requested


class Finding(BaseModel):
    code: str
    message: str  # blockers are worded for customers, review reasons for staff


class EligibilityReport(BaseModel):
    eligibility: Eligibility
    order_number: str
    reason_code: RefundReason
    currency: str | None = None
    payment_reference: str | None = None
    refundable_amount: Decimal = Decimal("0")
    amount: Decimal | None = None
    blockers: list[Finding] = Field(default_factory=list)
    review_reasons: list[Finding] = Field(default_factory=list)
    auto_approvable: bool = False
    existing_refund_number: str | None = None
    policy_sources: list[str] = Field(default_factory=list)


def _pick_payment(session: Session, order: Order) -> tuple[Payment | None, list[Payment]]:
    payments = payment_repository.for_order(session, order.id)
    paid = [p for p in payments if p.payment_status in _PAID]
    return (paid[-1] if paid else None), payments


def _normalise_reason(order: Order, reason: RefundReason) -> RefundReason:
    """An unexplained request for a cancelled order is about the cancellation."""
    if order.order_status is OrderStatus.CANCELLED and reason in (
        RefundReason.UNSPECIFIED, RefundReason.CHANGED_MIND
    ):
        return RefundReason.ORDER_CANCELLED
    return reason


def _order_findings(order: Order, reason: RefundReason, rules: BusinessRules, now: datetime) -> list[Finding]:
    status = order.order_status
    found: list[Finding] = []

    def add(code: str, message: str) -> None:
        found.append(Finding(code=code, message=message))

    if status is OrderStatus.DELIVERED:
        if reason in (RefundReason.NOT_DELIVERED, RefundReason.ORDER_CANCELLED):
            add("CONFLICTING_INFORMATION", "The request conflicts with the order being recorded as delivered")
        if order.delivered_at is None:
            add("DELIVERY_DATE_UNKNOWN", "No delivery date is recorded, so the window cannot be checked")
        elif (now - order.delivered_at).days > rules.refund_window_for(reason):
            add("OUTSIDE_WINDOW", f"Delivered more than {rules.refund_window_for(reason)} days ago")
    elif status is OrderStatus.CANCELLED:
        if order.tracking_number:
            add("CANCELLED_AFTER_DISPATCH", "The order has a tracking number although it is cancelled")
        if reason not in (RefundReason.ORDER_CANCELLED, RefundReason.DUPLICATE_CHARGE):
            add("CONFLICTING_INFORMATION", "The reason does not fit a cancelled order")
    elif status is not OrderStatus.RETURNED:
        add("ORDER_NOT_COMPLETE", f"The order is {status.value}: not delivered, cancelled or returned")
    return found


def evaluate(
    session: Session,
    order: Order,
    rules: BusinessRules,
    *,
    reason_code: RefundReason = RefundReason.UNSPECIFIED,
    amount: Decimal | None = None,
    policy_sources: list[str] | None = None,
    now: datetime | None = None,
) -> EligibilityReport:
    """Check ``order`` against the configured rules. Read-only.

    The caller must already have established that the actor may see this order.
    """
    now = now or datetime.now(UTC)
    reason = _normalise_reason(order, reason_code)
    report = EligibilityReport(
        eligibility=Eligibility.NOT_ELIGIBLE,
        order_number=order.order_number,
        reason_code=reason,
        policy_sources=policy_sources or [],
    )

    def block(code: str, message: str) -> EligibilityReport:
        report.blockers.append(Finding(code=code, message=message))
        return report

    open_refund = refund_repository.open_for_order(session, order.id)
    if open_refund is not None:
        report.existing_refund_number = open_refund.refund_number
        return block(
            "REFUND_ALREADY_OPEN",
            f"A refund request ({open_refund.refund_number}) for this order is already open",
        )

    payment, payments = _pick_payment(session, order)
    if payment is None:
        statuses = {p.payment_status for p in payments}
        if PaymentStatus.REFUNDED in statuses:
            return block("ALREADY_REFUNDED", "This order's payment is already recorded as refunded")
        if PaymentStatus.PENDING in statuses and order.order_status in (
            OrderStatus.DELIVERED, OrderStatus.RETURNED
        ):
            report.eligibility = Eligibility.REVIEW_REQUIRED
            report.review_reasons.append(Finding(
                code="PAYMENT_NOT_CONFIRMED",
                message="The order was fulfilled but no payment is recorded as completed",
            ))
            return report
        return block("NO_CONFIRMED_PAYMENT", "No successful payment is recorded for this order")

    report.payment_reference = payment.payment_reference
    report.currency = payment.currency
    report.refundable_amount = max(
        payment.amount - refund_repository.claimed_amount(session, payment.id), Decimal("0")
    )
    if report.refundable_amount <= 0:
        return block("ALREADY_REFUNDED", "The full payment has already been refunded or claimed")

    requested = report.refundable_amount if amount is None else Decimal(amount)
    if requested <= 0 or requested != requested.quantize(CENT) or requested > report.refundable_amount:
        return block(
            "INVALID_AMOUNT",
            f"The amount must be above zero and at most {report.refundable_amount} {payment.currency}",
        )
    report.amount = requested.quantize(CENT)

    findings = report.review_reasons
    if reason not in rules.refund_allowed_reasons:
        code = "REASON_MISSING" if reason is RefundReason.UNSPECIFIED else "REASON_NOT_COVERED"
        findings.append(Finding(code=code, message="The refund reason is missing or not covered by the rules"))
    paid = [p for p in payments if p.payment_status in _PAID]
    if reason is RefundReason.DUPLICATE_CHARGE:
        detail = "one successful payment" if len(paid) < 2 else f"{len(paid)} successful payments"
        findings.append(Finding(code="DUPLICATE_CHARGE_CHECK", message=f"Duplicate charge claimed; {detail} on record"))
    elif len(paid) > 1:
        findings.append(Finding(code="MULTIPLE_PAYMENTS", message="Several successful payments for one order"))
    if payment.payment_status is PaymentStatus.PARTIALLY_REFUNDED:
        findings.append(Finding(code="PARTIAL_REFUND_ON_RECORD", message="The payment was already partly refunded"))
    # A duplicate charge does not depend on what happened to the parcel.
    if reason is not RefundReason.DUPLICATE_CHARGE:
        findings.extend(_order_findings(order, reason, rules, now))
    since = now - timedelta(days=rules.refund_recent_request_days)
    if refund_repository.count_since(session, order.customer_id, since) >= rules.refund_recent_request_limit:
        findings.append(Finding(code="FREQUENT_REFUNDS", message="Many recent refund requests from this customer"))
    if refund_repository.was_rejected(session, order.id):
        findings.append(Finding(code="PREVIOUSLY_REJECTED", message="An earlier request for this order was rejected"))

    report.eligibility = Eligibility.REVIEW_REQUIRED if findings else Eligibility.ELIGIBLE
    report.auto_approvable = (
        report.eligibility is Eligibility.ELIGIBLE
        and reason in rules.refund_auto_approval_reasons
        and report.currency == rules.refund_auto_approval_currency
        and report.amount <= rules.refund_auto_approval_limit
        and (bool(report.policy_sources) or not rules.refund_auto_approval_requires_policy)
    )
    return report


def request_refund(
    session: Session,
    actor: Actor,
    order: Order,
    rules: BusinessRules,
    *,
    reason_code: RefundReason,
    idempotency_key: str,
    reason_text: str | None = None,
    amount: Decimal | None = None,
    conversation_id: uuid.UUID | None = None,
    policy_sources: list[str] | None = None,
) -> tuple[EligibilityReport | None, Refund | None, bool]:
    """Create a refund request if the rules allow one.

    Returns ``(report, refund, created)``. A repeated ``idempotency_key`` returns the
    original record with ``report=None``. ``APPROVED`` happens only through the automatic
    approval rules; everything else waits in ``PENDING_APPROVAL``.
    """
    if not idempotency_key or len(idempotency_key) > 200:
        raise InvalidInputError("An idempotency key of at most 200 characters is required")
    order_repository.lock(session, order.id)
    existing = refund_repository.by_idempotency_key(session, idempotency_key)
    if existing is not None:
        if existing.order_id != order.id:
            raise ConflictError("The idempotency key was already used for another order")
        return None, existing, False

    report = evaluate(
        session, order, rules,
        reason_code=reason_code, amount=amount, policy_sources=policy_sources,
    )
    payment, _ = _pick_payment(session, order)
    if report.eligibility is Eligibility.NOT_ELIGIBLE or report.amount is None or payment is None:
        audit_repository.record(
            session, actor, "refund.request_refused", "order", order.id,
            outcome=report.eligibility.value,
            codes=[f.code for f in report.blockers + report.review_reasons],
        )
        return report, None, False

    refund = refund_repository.add(session, Refund(
        refund_number=f"RFD-{datetime.now(UTC):%Y}-{secrets.token_hex(4).upper()}",
        order_id=order.id,
        payment_id=payment.id,
        customer_id=order.customer_id,
        amount=report.amount,
        currency=report.currency,
        reason_code=report.reason_code,
        reason_text=redact(reason_text)[:1000] if reason_text else None,
        status=RefundStatus.REQUESTED,
        idempotency_key=idempotency_key,
        conversation_id=conversation_id,
        evaluation=report.model_dump(mode="json", include={
            "eligibility", "review_reasons", "policy_sources", "auto_approvable", "refundable_amount",
        }),
    ))
    audit_repository.record(
        session, actor, "refund.requested", "refund", refund.id,
        refund_number=refund.refund_number, amount=str(refund.amount), currency=refund.currency,
    )
    if report.auto_approvable:
        _apply(session, Actor.system(), refund, RefundStatus.APPROVED,
               notes="Approved by the configured automatic-approval rules")
    else:
        _apply(session, Actor.system(), refund, RefundStatus.PENDING_APPROVAL)
    return report, refund, True


def transition(
    session: Session,
    actor: Actor,
    refund: Refund,
    status: RefundStatus,
    *,
    notes: str | None = None,
    provider_reference: str | None = None,
) -> Refund:
    """Staff or provider status change, checked against ``REFUND_TRANSITIONS``."""
    if status in (RefundStatus.COMPLETED, RefundStatus.FAILED):
        if actor.type is not ActorType.PAYMENT_PROVIDER:
            raise AuthorizationError("Only a payment provider confirmation can complete or fail a refund")
        if status is RefundStatus.COMPLETED and not provider_reference:
            raise InvalidInputError("A provider reference is required to complete a refund")
    else:
        verify_staff(session, actor)
    if status in (RefundStatus.APPROVED, RefundStatus.REJECTED) and refund.escalation_id:
        request = session.get(EscalationRequest, refund.escalation_id)
        if request.requires_approval and request.escalation_status in ticket_repository.OPEN_ESCALATIONS:
            # Deciding here would leave the paused conversation and the record out of step.
            raise ConflictError("Decide this refund through its approval request")
    return _apply(session, actor, refund, status, notes=notes, provider_reference=provider_reference)


def _apply(
    session: Session,
    actor: Actor,
    refund: Refund,
    status: RefundStatus,
    *,
    notes: str | None = None,
    provider_reference: str | None = None,
) -> Refund:
    previous = refund.status
    if status not in REFUND_TRANSITIONS[previous]:
        raise InvalidTransitionError(f"A refund cannot change from {previous} to {status}")
    now = datetime.now(UTC)
    refund.status = status
    if notes:
        refund.decision_notes = redact(notes)[:2000]
    if status in (RefundStatus.APPROVED, RefundStatus.REJECTED):
        refund.decided_by_id = actor.user_id
        refund.decided_at = now
    if provider_reference:
        refund.provider_reference = provider_reference
    if status is RefundStatus.COMPLETED:
        refund.completed_at = now
    session.flush()
    if status is RefundStatus.COMPLETED:
        _mark_payment_refunded(session, refund)
    audit_repository.record(
        session, actor, "refund.status_changed", "refund", refund.id, old=previous.value, new=status.value
    )
    logger.info("refund=%s status=%s->%s actor=%s", refund.refund_number, previous, status, actor.type)
    return refund


def _mark_payment_refunded(session: Session, refund: Refund) -> None:
    payment = session.get(Payment, refund.payment_id)
    completed = sum(
        (r.amount for r in refund_repository.list_for_customer(
            session, refund.customer_id, order_id=refund.order_id, limit=100)
         if r.payment_id == payment.id and r.status is RefundStatus.COMPLETED),
        Decimal("0"),
    )
    payment.payment_status = (
        PaymentStatus.REFUNDED if completed >= payment.amount else PaymentStatus.PARTIALLY_REFUNDED
    )
    session.flush()
