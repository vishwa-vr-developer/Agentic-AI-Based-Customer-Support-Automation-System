from __future__ import annotations

import uuid

from fastapi import APIRouter

from app.api.dependencies import ContainerDep, CustomerUser, NewestFirst, StaffUser
from app.schemas.api import (
    CustomerOut,
    Envelope,
    OrderSummaryOut,
    Page,
    PaymentOut,
    TicketOut,
    ok,
)

router = APIRouter(prefix="/customers", tags=["Customers"])


@router.get("/me", response_model=Envelope[CustomerOut], summary="Your profile",
            response_model_exclude_unset=True)
def my_profile(container: ContainerDep, principal: CustomerUser):
    actor = principal.actor
    return ok(container.tools.customers.get_profile(actor, actor.customer_id).unwrap())


@router.get("/me/orders", response_model=Envelope[Page[OrderSummaryOut]], summary="Your orders")
def my_orders(container: ContainerDep, principal: CustomerUser, paging: NewestFirst):
    actor = principal.actor
    return ok(container.tools.orders.page(actor, actor.customer_id, **paging.as_kwargs()).unwrap())


@router.get("/me/payments", response_model=Envelope[Page[PaymentOut]], summary="Your payments",
            response_model_exclude_unset=True)
def my_payments(container: ContainerDep, principal: CustomerUser, paging: NewestFirst):
    """Masked payment records, newest order first. Risk flags are never included."""
    actor = principal.actor
    return ok(container.tools.payments.page(actor, actor.customer_id, **paging.as_kwargs()).unwrap())


@router.get("/me/tickets", response_model=Envelope[Page[TicketOut]], summary="Your support tickets",
            response_model_exclude_unset=True)
def my_tickets(container: ContainerDep, principal: CustomerUser, paging: NewestFirst):
    actor = principal.actor
    result = container.tools.tickets.page(actor, customer_id=actor.customer_id, **paging.as_kwargs())
    return ok(result.unwrap())


@router.get("/{customer_id}", response_model=Envelope[CustomerOut], summary="Customer lookup (staff)",
            response_model_exclude_unset=True)
def get_customer(customer_id: uuid.UUID, container: ContainerDep, principal: StaffUser):
    customers, actor = container.tools.customers, principal.actor
    profile = customers.get_profile(actor, customer_id).unwrap()
    return ok(profile | customers.get_account_status(actor, customer_id).unwrap())
