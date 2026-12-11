"""Local accounts: sign-in, password changes and provisioning.

There is no self-registration. Accounts are created by an operator
(``scripts/manage_users.py``).
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core import security
from app.core.authorization import Actor
from app.core.exceptions import AuthenticationError, ConflictError, InvalidInputError
from app.models import Customer, User, UserRole
from app.repositories import audit_repository, user_repository

BAD_CREDENTIALS = "Incorrect email or password"


def authenticate(session: Session, email: str, password: str) -> User | None:
    """The user, or None. Wrong password, unknown email and inactive account look alike.

    Returns None instead of raising so that the audit row of a failure is committed.
    """
    user = user_repository.get_by_email(session, email)
    valid = security.verify_password(user.hashed_password if user else None, password)
    if user is None or not valid or not user.is_active:
        audit_repository.record(
            session, Actor.system(), "auth.login", "user", user.id if user else None, outcome="DENIED"
        )
        return None
    if security.needs_rehash(user.hashed_password):
        user.hashed_password = security.hash_password(password)
    audit_repository.record(session, Actor.system(), "auth.login", "user", user.id)
    return user


def set_password(session: Session, user: User, password: str) -> None:
    if not security.MIN_PASSWORD_CHARS <= len(password) <= security.MAX_PASSWORD_CHARS:
        raise InvalidInputError(
            f"The password must have {security.MIN_PASSWORD_CHARS} to "
            f"{security.MAX_PASSWORD_CHARS} characters"
        )
    user.hashed_password = security.hash_password(password)
    audit_repository.record(session, Actor.system(), "auth.password_set", "user", user.id)


def change_password(session: Session, user: User, current: str, new: str) -> None:
    if not security.verify_password(user.hashed_password, current):
        raise AuthenticationError("The current password is incorrect")
    set_password(session, user, new)


def create_user(
    session: Session, *, email: str, full_name: str, role: UserRole, password: str
) -> User:
    """A new account; customers also get their customer profile."""
    email = email.strip().lower()
    if email.count("@") != 1 or email.startswith("@") or email.endswith("@") or len(email) > 255:
        raise InvalidInputError("A valid email address is required")
    if not full_name.strip():
        raise InvalidInputError("A name is required")
    if user_repository.get_by_email(session, email) is not None:
        raise ConflictError("An account with this email already exists")
    user = User(email=email, full_name=full_name.strip()[:255], role=role, hashed_password="!")
    session.add(user)
    session.flush()
    if role is UserRole.CUSTOMER:
        session.add(Customer(user_id=user.id))
        session.flush()
    set_password(session, user, password)
    return user
