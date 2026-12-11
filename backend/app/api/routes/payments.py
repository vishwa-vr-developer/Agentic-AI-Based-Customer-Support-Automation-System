from __future__ import annotations

from fastapi import APIRouter

from app.api.dependencies import ContainerDep, CurrentUser, RecordRef, lookup_key
from app.schemas.api import Envelope, PaymentOut, ok

router = APIRouter(prefix="/payments", tags=["Payments"])


@router.get("/{payment_id}", response_model=Envelope[PaymentOut], summary="One payment",
            response_model_exclude_unset=True)
def get_payment(payment_id: RecordRef, container: ContainerDep, principal: CurrentUser):
    """By UUID or transaction reference. The method is masked; lookups are audited.
    Risk flags are returned to support staff only."""
    result = container.tools.payments.get_payment(
        principal.actor, **lookup_key(payment_id, "payment_id", "reference")
    ).unwrap()
    payment = result["payments"][0]
    if principal.is_staff:
        payment = payment | {"risk_flags": result["risk_flags"]}
    return ok(payment)
