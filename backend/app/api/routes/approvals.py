"""Human approval queue. Support agents and administrators only."""

from __future__ import annotations

import uuid

from fastapi import APIRouter

from app.api.dependencies import ContainerDep, OldestFirst, Principal, StaffUser, rate_limit
from app.schemas.api import ApprovalDecisionOut, ApprovalOut, Decision, Envelope, Page, ok
from app.services import review_service

router = APIRouter(prefix="/approvals", tags=["Approvals"])


@router.get("/pending", response_model=Envelope[Page[ApprovalOut]], summary="Requests awaiting a decision",
            response_model_exclude_unset=True)
def pending(container: ContainerDep, principal: StaffUser, paging: OldestFirst):
    result = container.tools.approvals.page_pending(principal.actor, **paging.as_kwargs()).unwrap()
    result["items"] = [review_service.approval_payload(item) for item in result["items"]]
    return ok(result)


@router.get("/{approval_id}", response_model=Envelope[ApprovalOut], summary="One request with its context",
            response_model_exclude_unset=True)
def get_approval(approval_id: uuid.UUID, container: ContainerDep, principal: StaffUser):
    approval = container.tools.approvals.get(principal.actor, approval_id).unwrap()
    return ok(review_service.approval_payload(approval))


def _decide(
    container: ContainerDep, principal: Principal, approval_id: uuid.UUID, approved: bool, reason: str
) -> dict:
    result = review_service.decide_approval(
        container.tools, container.agents, principal.actor, approval_id, approved=approved, reason=reason
    )
    return ok(result, "Approved" if approved else "Rejected")


@router.post("/{approval_id}/approve", response_model=Envelope[ApprovalDecisionOut], summary="Approve",
             response_model_exclude_unset=True, dependencies=[rate_limit("write")])
def approve(approval_id: uuid.UUID, body: Decision, container: ContainerDep, principal: StaffUser):
    """Records the decision and resumes the paused conversation on its original thread.
    A request can be decided once; an expired one can only be rejected."""
    return _decide(container, principal, approval_id, True, body.reason)


@router.post("/{approval_id}/reject", response_model=Envelope[ApprovalDecisionOut], summary="Reject",
             response_model_exclude_unset=True, dependencies=[rate_limit("write")])
def reject(approval_id: uuid.UUID, body: Decision, container: ContainerDep, principal: StaffUser):
    return _decide(container, principal, approval_id, False, body.reason)
