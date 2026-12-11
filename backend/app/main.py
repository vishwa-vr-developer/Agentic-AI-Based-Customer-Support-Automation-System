"""The FastAPI application.

Run from ``backend/``::

    uvicorn app.main:app --reload          # development
    python -m app.main                     # uses BACKEND_HOST / BACKEND_PORT

Run a single worker process: conversation locks and rate limits live in memory.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware

from app import __version__
from app.api.dependencies import Container
from app.api.errors import register_exception_handlers
from app.api.routes import (
    approvals,
    auth,
    chat,
    conversations,
    customers,
    health,
    knowledge_base,
    orders,
    payments,
    refunds,
    tickets,
)
from app.core.config import ApiSettings, get_api_settings
from app.core.logging import configure_logging
from app.core.production import check_production_settings
from app.database.connection import dispose_engines
from app.middleware.body_limit import BodyLimitMiddleware
from app.middleware.request_context import REQUEST_ID_HEADER, RequestContextMiddleware
from app.schemas.api import ErrorResponse

logger = logging.getLogger(__name__)

API_PREFIX = "/api/v1"
UPLOAD_PATH = f"{API_PREFIX}/knowledge-base/documents"
UPLOAD_OVERHEAD = 64 * 1024  # multipart boundaries and form fields

DESCRIPTION = """
Customer support automation: chat with a LangGraph multi-agent assistant, and manage
orders, payments, refunds, tickets, human approvals and the knowledge base.

**Authentication.** `POST /api/v1/auth/login` (form fields `username` = email, `password`)
returns a bearer token; send it as `Authorization: Bearer <token>`. In this page use
**Authorize**.

**Roles.** `CUSTOMER` reaches only their own records. `SUPPORT_AGENT` reads support records,
updates tickets and decides approvals. `ADMIN` can also manage the knowledge base.

**Responses.** `{success, message, data, error}`, except the chat reply, the token and health
probes. Errors carry `error.code`. Every response has an `X-Request-ID`.

No endpoint moves money: an approved refund is authorised, not paid.
"""

TAGS = [
    {"name": "Authentication", "description": "Sign in and account"},
    {"name": "Chat", "description": "The support assistant"},
    {"name": "Conversations", "description": "History of chats"},
    {"name": "Customers", "description": "Own profile, orders and tickets"},
    {"name": "Orders", "description": "Stored order information"},
    {"name": "Payments", "description": "Masked payment records, read-only"},
    {"name": "Refunds", "description": "Requests and staff decisions"},
    {"name": "Tickets", "description": "Support cases"},
    {"name": "Approvals", "description": "Human-in-the-loop queue (staff)"},
    {"name": "Knowledge base", "description": "RAG documents (staff and admin)"},
    {"name": "Health", "description": "Probes"},
]

_ERROR_RESPONSES = {
    status: {"model": ErrorResponse, "description": description}
    for status, description in (
        (401, "Not authenticated"), (403, "Not allowed"), (404, "Not found"),
        (409, "Conflicts with the current state"), (413, "Request too large"),
        (422, "Invalid request"), (429, "Too many requests"), (503, "Dependency unavailable"),
    )
}


def create_app(settings: ApiSettings | None = None, container: Container | None = None) -> FastAPI:
    """Build the application. Opens no database or AI connection.

    Raises:
        ConfigurationError: ``SECRET_KEY`` is missing or too short, or the settings are
            unsafe for ``APP_ENV=production``.
    """
    settings = settings or (container.settings if container else get_api_settings())
    settings.require_secret()
    configure_logging(settings.log_level, json_format=settings.log_format == "json")
    if container is None and settings.is_production:  # a real start, not a test's container
        check_production_settings(settings)
    # Our request log replaces it: uvicorn's would record query strings.
    logging.getLogger("uvicorn.access").disabled = True
    # The server's own messages go through our handler: same format, and redacted.
    for name in ("uvicorn", "uvicorn.error"):
        server_logger = logging.getLogger(name)
        server_logger.handlers.clear()
        server_logger.propagate = True
    container = container or Container(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        logger.info("API started (environment=%s, docs=%s)", settings.app_env, settings.docs_enabled)
        yield
        container.chat_executor.shutdown(cancel_futures=True)  # running turns finish first
        container.agents.close()
        dispose_engines()

    docs = settings.docs_enabled
    app = FastAPI(
        title="Agentic AI Customer Support API",
        version=__version__,
        description=DESCRIPTION,
        openapi_tags=TAGS,
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
        lifespan=lifespan,
    )
    app.state.container = container
    register_exception_handlers(app)

    upload_limit = container.rag_settings.max_file_bytes + UPLOAD_OVERHEAD
    app.add_middleware(  # innermost
        BodyLimitMiddleware,
        limit_for=lambda path: upload_limit if path == UPLOAD_PATH else settings.max_request_bytes,
    )
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "Idempotency-Key", REQUEST_ID_HEADER],
            expose_headers=[REQUEST_ID_HEADER, "Retry-After"],
            allow_credentials=False,  # bearer tokens, no cookies
        )
    if settings.trusted_hosts:
        # localhost is always accepted: container health checks use it.
        app.add_middleware(
            TrustedHostMiddleware, allowed_hosts=[*settings.trusted_hosts, "localhost", "127.0.0.1"]
        )
    app.add_middleware(RequestContextMiddleware)  # outermost

    app.include_router(health.router)
    api = APIRouter(prefix=API_PREFIX, responses=_ERROR_RESPONSES)
    for module in (auth, chat, conversations, customers, orders, payments, refunds, tickets,
                   approvals, knowledge_base):
        api.include_router(module.router)
    app.include_router(api)
    return app


def __getattr__(name: str):
    """``app.main:app`` is built on first use, so importing this module needs no secrets."""
    if name == "app":
        globals()["app"] = create_app()
        return globals()["app"]
    raise AttributeError(name)


if __name__ == "__main__":
    import uvicorn

    api_settings = get_api_settings()
    uvicorn.run(
        create_app(api_settings), host=api_settings.backend_host, port=api_settings.backend_port,
        access_log=False,  # our request log replaces it
    )
