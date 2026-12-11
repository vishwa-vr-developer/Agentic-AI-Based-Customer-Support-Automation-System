from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Response

from app.api.dependencies import (
    ContainerDep,
    CurrentUser,
    CustomerUser,
    NewestFirst,
    Principal,
    RecordRef,
    StaffUser,
    lookup_key,
    rate_limit,
)
from app.api.errors import ApiError
from app.models import RefundStatus
from app.schemas.api import (
    Decision,
    Envelope,
    Page,
    RefundCreate,
    RefundDecisionOut,
    RefundOut,
    RefundSubmissionOut,
    ok,
)
from app.services import review_service

router = APIRouter(prefix="/refunds", tags=["Refunds"])

IdempotencyKey = Annotated[
    str,
    Header(alias="Idempotency-Key", min_length=8, max_length=100, pattern=r"^[A-Za-z0-9._:\-]+$",
           description="A new value for each new request; repeat it when retrying"),
]


@router.post("", response_model=Envelope[RefundSubmissionOut], status_code=201, summary="Request a refund",
             response_model_exclude_unset=True, dependencies=[rate_limit("write")],
             responses={200: {"description": "Same Idempotency-Key: the original request"},
                        202: {"description": "No refund record yet; staff must check the order"}})
def create_refund(
    body: RefundCreate,
    response: Response,
    container: ContainerDep,
    principal: CustomerUser,
    idempotency_key: IdempotencyKey,
):
    """Eligibility follows the configured rules. A request is never a completed refund."""
    try:
        outcome = review_service.submit_refund(
            container.tools, principal.actor,
            order_number=body.order_number, reason_code=body.reason_code,
            reason_text=body.reason_text, amount=body.amount, idempotency_key=idempotency_key,
        )
    except review_service.RefundNotAllowedError as exc:
        raise ApiError(409, "REFUND_NOT_ALLOWED", str(exc), details=exc.blockers) from None
    if outcome["refund"] is None:
        response.status_code = 202
        return ok(outcome, "Your request needs a check by our team. Nothing has been refunded.")
    if not outcome["created"]:
        response.status_code = 200
        return ok(outcome, "This request was already received")
    return ok(outcome, "Refund request recorded. No money has been returned yet.")


@router.get("", response_model=Envelope[Page[RefundOut]], summary="List refund requests",
            response_model_exclude_unset=True)
def list_refunds(
    container: ContainerDep,
    principal: CurrentUser,
    paging: NewestFirst,
    status: RefundStatus | None = None,
    customer_id: uuid.UUID | None = None,
):
    result = container.tools.refunds.page(
        principal.actor, status=status, customer_id=customer_id, **paging.as_kwargs()
    )
    return ok(result.unwrap())


def _find(container: ContainerDep, principal: Principal, ref: str) -> dict:
    key = lookup_key(ref, "refund_id", "refund_number")
    return container.tools.refunds.get_refund(principal.actor, **key).unwrap()


@router.get("/{refund_id}", response_model=Envelope[RefundOut], summary="One refund request",
            response_model_exclude_unset=True)
def get_refund(refund_id: RecordRef, container: ContainerDep, principal: CurrentUser):
    return ok(_find(container, principal, refund_id))


def _decide(container, principal: Principal, ref: str, approved: bool, reason: str) -> dict:
    result = review_service.decide_refund(
        container.tools, container.agents, principal.actor, _find(container, principal, ref),
        approved=approved, reason=reason,
    )
    return ok(result, "Refund approved. No money has been returned yet." if approved else "Refund rejected")


@router.post("/{refund_id}/approve", response_model=Envelope[RefundDecisionOut], summary="Approve (staff)",
             response_model_exclude_unset=True, dependencies=[rate_limit("write")])
def approve_refund(refund_id: RecordRef, body: Decision, container: ContainerDep, principal: StaffUser):
    """Records who approved, when and why, and resumes the paused conversation if there is
    one. Approval authorises the refund; it does not send money."""
    return _decide(container, principal, refund_id, True, body.reason)


@router.post("/{refund_id}/reject", response_model=Envelope[RefundDecisionOut], summary="Reject (staff)",
             response_model_exclude_unset=True, dependencies=[rate_limit("write")])
def reject_refund(refund_id: RecordRef, body: Decision, container: ContainerDep, principal: StaffUser):
    return _decide(container, principal, refund_id, False, body.reason)
