"""Dependency injection for the routes: shared services, the caller and common parameters."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

from fastapi import Depends, Path, Query, Request
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.core.authorization import Actor
from app.core.config import ApiSettings
from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.security import decode_access_token
from app.database.session import get_session_factory, session_scope
from app.middleware.rate_limit import RateLimiter
from app.models import UserRole
from app.rag.config import RagSettings, get_rag_settings
from app.rag.ingestion_service import IngestionService
from app.rag.retrieval_service import RetrievalService, create_retrieval_service
from app.repositories import user_repository
from app.services.agent_service import AgentService
from app.services.health_service import check_readiness
from app.tools.toolkit import SupportTools


@dataclass
class Container:
    """Process-wide services. Tests replace any of them.

    Nothing here opens a connection until it is used.
    """

    settings: ApiSettings
    session_factory: Callable[[], Session] = field(default=lambda: get_session_factory()())
    tools: SupportTools | None = None
    agents: AgentService = field(default_factory=AgentService)
    ingestion: Callable[[], IngestionService] = field(default=IngestionService)
    retrieval: Callable[[], RetrievalService | None] = field(default=create_retrieval_service)
    rag_settings: RagSettings = field(default_factory=get_rag_settings)
    readiness: Callable[[], tuple[bool, dict[str, str]]] = field(default=check_readiness)
    limiter: RateLimiter = field(default_factory=RateLimiter)
    chat_executor: ThreadPoolExecutor = field(init=False)

    def __post_init__(self) -> None:
        # Not the event loop's default pool: that has only CPU count + 4 threads (at most 32).
        self.chat_executor = ThreadPoolExecutor(self.settings.chat_max_concurrency, "chat")
        # Record ids are exposed to API clients but not to the agents' own tools.
        self.tools = self.tools or SupportTools.create(self.session_factory, include_ids=True)


def get_container(request: Request) -> Container:
    return request.app.state.container


ContainerDep = Annotated[Container, Depends(get_container)]


# ------------------------------------------------------------------ the caller
@dataclass(frozen=True)
class Principal:
    """The authenticated user, as stored in the database right now."""

    user_id: uuid.UUID
    email: str
    full_name: str
    role: UserRole
    customer_id: uuid.UUID | None

    @property
    def is_staff(self) -> bool:
        return self.role in (UserRole.SUPPORT_AGENT, UserRole.ADMIN)

    @property
    def actor(self) -> Actor:
        if self.is_staff:
            return Actor.staff(self.user_id, self.role)
        if self.customer_id is None:
            raise AuthorizationError("This account has no customer profile")
        return Actor.customer(self.customer_id)


_bearer = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)


def get_principal(container: ContainerDep, token: Annotated[str | None, Depends(_bearer)]) -> Principal:
    if not token:
        raise AuthenticationError("Authentication is required")
    user_id = decode_access_token(token, container.settings)
    with session_scope(container.session_factory) as session:
        user = user_repository.get(session, user_id)
        if user is None or not user.is_active:
            raise AuthenticationError("Invalid authentication token")
        return Principal(
            user.id, user.email, user.full_name, user.role,
            user.customer.id if user.customer else None,
        )


CurrentUser = Annotated[Principal, Depends(get_principal)]


def _require(*roles: UserRole) -> Callable[[Principal], Principal]:
    def dependency(principal: CurrentUser) -> Principal:
        if principal.role not in roles:
            raise AuthorizationError("Your account is not allowed to do this")
        principal.actor  # noqa: B018 - a customer without a profile is refused here
        return principal

    return dependency


CustomerUser = Annotated[Principal, Depends(_require(UserRole.CUSTOMER))]
StaffUser = Annotated[Principal, Depends(_require(UserRole.SUPPORT_AGENT, UserRole.ADMIN))]
AdminUser = Annotated[Principal, Depends(_require(UserRole.ADMIN))]


# ---------------------------------------------------------------- rate limits
def check_rate(container: Container, bucket: str, key: str, limit: int) -> None:
    if not container.settings.rate_limit_enabled:
        return
    wait = container.limiter.hit(f"{bucket}:{key}", limit)
    if wait:
        raise ApiError(
            429, "RATE_LIMITED", "Too many requests; please slow down",
            headers={"Retry-After": str(wait)},
        )


def rate_limit(bucket: Literal["chat", "write", "upload"]) -> Any:
    """Per authenticated user."""

    def dependency(container: ContainerDep, principal: CurrentUser) -> None:
        limit = getattr(container.settings, f"rate_limit_{bucket}_per_minute")
        check_rate(container, bucket, str(principal.user_id), limit)

    return Depends(dependency)


# ----------------------------------------------------------- common parameters
@dataclass(frozen=True)
class Paging:
    page: int
    page_size: int
    newest_first: bool

    def as_kwargs(self) -> dict[str, Any]:
        return {"page": self.page, "page_size": self.page_size, "newest_first": self.newest_first}


def _paging(default_order: str) -> Callable[..., Paging]:
    def dependency(
        page: Annotated[int, Query(ge=1, le=100_000)] = 1,
        page_size: Annotated[int, Query(ge=1, le=100)] = 20,
        order: Annotated[Literal["asc", "desc"], Query(description="By creation time")] = default_order,
    ) -> Paging:
        return Paging(page, page_size, order == "desc")

    return dependency


NewestFirst = Annotated[Paging, Depends(_paging("desc"))]
OldestFirst = Annotated[Paging, Depends(_paging("asc"))]

# A record's UUID or its business number (for example ORD-2026-1001).
RecordRef = Annotated[str, Path(pattern=r"^[A-Za-z0-9][A-Za-z0-9\-]{2,49}$", description="UUID or reference number")]


def lookup_key(ref: str, id_field: str, number_field: str) -> dict[str, Any]:
    try:
        return {id_field: uuid.UUID(ref)}
    except ValueError:
        return {number_field: ref}
