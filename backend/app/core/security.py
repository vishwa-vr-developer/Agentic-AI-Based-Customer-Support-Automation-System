"""Password hashing (Argon2id) and JWT access tokens.

A token only says *who* is calling. Role and active state are read from the database on
every request, so deactivating a user or changing a role takes effect immediately.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import ApiSettings
from app.core.exceptions import AuthenticationError

MIN_PASSWORD_CHARS = 10
MAX_PASSWORD_CHARS = 128
_hasher = PasswordHasher()
# Verified when there is no account, so that both cases take the same time.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(24))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored_hash: str | None, password: str) -> bool:
    """False for a wrong password, a missing account and unusable (seed) hashes alike."""
    usable = bool(stored_hash) and stored_hash.startswith("$argon2")
    try:
        _hasher.verify(stored_hash if usable else _DUMMY_HASH, password)
    except (VerificationError, InvalidHashError):
        return False
    return usable


def needs_rehash(stored_hash: str) -> bool:
    return _hasher.check_needs_rehash(stored_hash)


def create_access_token(user_id: uuid.UUID, settings: ApiSettings, *, now: datetime | None = None) -> str:
    issued = now or datetime.now(UTC)
    claims = {
        "sub": str(user_id),
        "iss": settings.jwt_issuer,
        "iat": issued,
        "exp": issued + timedelta(minutes=settings.access_token_expire_minutes),
        "jti": uuid.uuid4().hex,
        "typ": "access",
    }
    return jwt.encode(claims, settings.require_secret(), algorithm=settings.jwt_algorithm)


def decode_access_token(token: str, settings: ApiSettings) -> uuid.UUID:
    """The user id of a valid, unexpired access token.

    Raises:
        AuthenticationError: anything else.
    """
    try:
        claims = jwt.decode(
            token,
            settings.require_secret(),
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            options={"require": ["sub", "iss", "iat", "exp"]},
        )
        if claims.get("typ") != "access":
            raise AuthenticationError("Invalid authentication token")
        return uuid.UUID(claims["sub"])
    except jwt.ExpiredSignatureError as exc:
        raise AuthenticationError("The authentication token has expired") from exc
    except (jwt.InvalidTokenError, ValueError, TypeError) as exc:
        raise AuthenticationError("Invalid authentication token") from exc
