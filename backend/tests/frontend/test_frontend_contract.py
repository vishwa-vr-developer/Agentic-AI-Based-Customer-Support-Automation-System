"""The Streamlit frontend matches this API: endpoints and shared values (no database)."""

from __future__ import annotations

import inspect
import re
import sys
from pathlib import Path

import pytest

from app.main import create_app
from app.models import (
    OrderStatus,
    RefundReason,
    RefundStatus,
    TicketPriority,
    TicketStatus,
    UserRole,
)
from app.schemas.api import TicketCreate
from tests.fixtures.api_fakes import api_settings

FRONTEND = Path(__file__).resolve().parents[3] / "frontend"
pytest.importorskip("streamlit")
sys.path.append(str(FRONTEND))  # appended, so that ``app`` stays the backend package

from api import endpoints  # noqa: E402
from utils import constants  # noqa: E402

_CALL = re.compile(
    r'self\.(?:_get|_post)\(\s*f?"([^"]+)"|self\.request\(\s*"(\w+)",\s*(?:f"\{V1\}|f?")([^"]+)"'
)


def _normalise(path: str) -> str:
    return re.sub(r"\{[^}]*\}\}?", "{}", path)


def test_every_endpoint_the_frontend_calls_exists():
    schema = create_app(api_settings()).openapi()
    offered = {
        (method.upper(), _normalise(path.removeprefix("/api/v1")))
        for path, operations in schema["paths"].items() for method in operations
    }
    called = set()
    for name, function in inspect.getmembers(endpoints.SupportApi, inspect.isfunction):
        if name.startswith("_") or name not in endpoints.SupportApi.__dict__:
            continue
        source = inspect.getsource(function)
        match = _CALL.search(source)
        assert match, f"cannot read the path of {name}"
        if match.group(1):
            method = "GET" if "self._get(" in source else "POST"
            path = match.group(1)
        else:
            method, path = match.group(2), match.group(3)
        if name == "decide_approval":  # the action is part of the path
            called |= {("POST", "/approvals/{}/approve"), ("POST", "/approvals/{}/reject")}
        else:
            called.add((method, _normalise(path)))
    assert len(called) > 25
    assert called - offered == set()


def test_shared_values_match_the_backend():
    def values(enum) -> set[str]:
        return {member.value for member in enum}

    assert set(constants.TICKET_STATUSES) == values(TicketStatus)
    assert set(constants.PRIORITIES) == values(TicketPriority)
    assert set(constants.ORDER_PENDING_STATUSES) == values(OrderStatus) - {"DELIVERED", "CANCELLED", "RETURNED"}
    assert set(constants.REFUND_REASONS) == values(RefundReason) - {"UNSPECIFIED"}
    assert set(constants.REFUND_PENDING_STATUSES) <= values(RefundStatus)
    assert {constants.CUSTOMER, constants.SUPPORT_AGENT, constants.ADMIN} == values(UserRole)
    categories = TicketCreate.model_json_schema()["properties"]["category"]["enum"]
    assert list(constants.TICKET_CATEGORIES) == categories


def test_the_frontend_does_not_reach_around_the_api():
    """No database driver, ORM, agent or model code in the frontend."""
    forbidden = re.compile(
        r"^\s*(?:from|import)\s+(app\.|app\b|sqlalchemy|psycopg|langgraph|langchain|google|pgvector)", re.M
    )
    sources = [p for p in FRONTEND.rglob("*.py")]
    assert len(sources) > 20
    assert [p.name for p in sources if forbidden.search(p.read_text(encoding="utf-8"))] == []
