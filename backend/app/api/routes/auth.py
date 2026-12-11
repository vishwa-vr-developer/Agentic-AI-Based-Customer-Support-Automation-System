from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.security import OAuth2PasswordRequestForm

from app.api.dependencies import ContainerDep, CurrentUser, check_rate, rate_limit
from app.core.exceptions import AuthenticationError
from app.core.security import create_access_token
from app.database.session import session_scope
from app.repositories import user_repository
from app.schemas.api import Envelope, PasswordChange, TokenResponse, UserOut, ok
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/login", response_model=TokenResponse, summary="Sign in and get an access token")
def login(
    request: Request,
    container: ContainerDep,
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
):
    """OAuth2 password flow: send `username` (the email address) and `password` as form fields."""
    settings = container.settings
    email = form.username.strip().lower()[:255]
    client = request.client.host if request.client else "unknown"
    check_rate(container, "login-ip", client, settings.rate_limit_login_per_minute)
    check_rate(container, "login-user", email, settings.rate_limit_login_per_minute)
    if len(form.password) > 128 or "\x00" in email:
        raise AuthenticationError(auth_service.BAD_CREDENTIALS)
    with session_scope(container.session_factory) as session:
        user = auth_service.authenticate(session, email, form.password)
        user_id = user.id if user else None
    if user_id is None:
        raise AuthenticationError(auth_service.BAD_CREDENTIALS)
    return TokenResponse(
        access_token=create_access_token(user_id, settings),
        expires_in=settings.access_token_expire_minutes * 60,
    )


@router.get("/me", response_model=Envelope[UserOut], summary="The signed-in account")
def me(principal: CurrentUser):
    return ok({
        "user_id": principal.user_id, "email": principal.email, "full_name": principal.full_name,
        "role": principal.role.value, "customer_id": principal.customer_id,
    })


@router.post(
    "/password", response_model=Envelope[None], summary="Change your password",
    dependencies=[rate_limit("write")],
)
def change_password(body: PasswordChange, container: ContainerDep, principal: CurrentUser):
    """Tokens issued before the change stay valid until they expire."""
    with session_scope(container.session_factory) as session:
        user = user_repository.get(session, principal.user_id)
        auth_service.change_password(session, user, body.current_password, body.new_password)
    return ok(None, "Password changed")
