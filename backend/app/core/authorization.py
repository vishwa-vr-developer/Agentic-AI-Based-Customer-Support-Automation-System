"""Who is acting, and on whose records.

An :class:`Actor` is built only by trusted server code (the agent service from the
authenticated ``customer_id``; the API layer from the login in Phase 7). Nothing a model
or a customer writes can create or change one.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.exceptions import AuthorizationError
from app.models import ActorType, User, UserRole

_STAFF = (ActorType.SUPPORT_AGENT, ActorType.ADMIN)


@dataclass(frozen=True)
class Actor:
    type: ActorType
    user_id: uuid.UUID | None = None
    customer_id: uuid.UUID | None = None

    @classmethod
    def customer(cls, customer_id: uuid.UUID) -> Actor:
        return cls(ActorType.CUSTOMER, customer_id=customer_id)

    @classmethod
    def staff(cls, user_id: uuid.UUID, role: UserRole = UserRole.SUPPORT_AGENT) -> Actor:
        if role not in (UserRole.SUPPORT_AGENT, UserRole.ADMIN):
            raise AuthorizationError("Only support staff or administrators are staff actors")
        return cls(ActorType(role.value), user_id=user_id)

    @classmethod
    def system(cls) -> Actor:
        return cls(ActorType.SYSTEM)

    @property
    def is_staff(self) -> bool:
        return self.type in _STAFF

    @property
    def audit_id(self) -> uuid.UUID | None:
        return self.user_id or self.customer_id


def verify_staff(session: Session, actor: Actor) -> User:
    """The staff member must exist, be active and still hold a staff role."""
    user = session.get(User, actor.user_id) if actor.is_staff and actor.user_id else None
    if user is None or not user.is_active or user.role not in (UserRole.SUPPORT_AGENT, UserRole.ADMIN):
        raise AuthorizationError("This action is restricted to active support staff")
    return user


def customer_scope(session: Session, actor: Actor, requested: uuid.UUID | None = None) -> uuid.UUID | None:
    """The customer whose records ``actor`` may touch (``None`` = any, for staff/system).

    Raises:
        AuthorizationError: a customer asked for somebody else's records.
    """
    if actor.type is ActorType.CUSTOMER:
        if actor.customer_id is None or (requested is not None and requested != actor.customer_id):
            raise AuthorizationError("Access to another customer's records is not allowed")
        return actor.customer_id
    if actor.is_staff:
        verify_staff(session, actor)
        return requested
    if actor.type is ActorType.SYSTEM:
        return requested
    raise AuthorizationError("This actor cannot access customer records")
