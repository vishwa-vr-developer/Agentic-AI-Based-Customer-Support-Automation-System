from __future__ import annotations

from fastapi import APIRouter

from app.api.dependencies import ContainerDep, CurrentUser, RecordRef, lookup_key
from app.schemas.api import Envelope, OrderOut, ok

router = APIRouter(prefix="/orders", tags=["Orders"])


@router.get("/{order_id}", response_model=Envelope[OrderOut], summary="One order",
            response_model_exclude_unset=True)
def get_order(order_id: RecordRef, container: ContainerDep, principal: CurrentUser):
    """By UUID or order number. Another customer's order is reported as not found.
    Missing tracking or delivery information is `null`, never estimated."""
    result = container.tools.orders.get_order(
        principal.actor, include_address=True, **lookup_key(order_id, "order_id", "order_number")
    )
    return ok(result.unwrap())
