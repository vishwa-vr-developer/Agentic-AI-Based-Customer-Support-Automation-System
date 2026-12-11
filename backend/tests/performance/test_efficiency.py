"""Efficiency that can be checked deterministically: query counts, index use, model calls.

Timings depend on the machine, so they are measured by ``scripts/load_test.py`` instead.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlalchemy import event, text

from app.core.logging import current_request_id
from app.models import AuditLog
from app.services import chat_service
from tests.fixtures.api_fakes import Api
from tests.fixtures.rag_fakes import embedded_texts


@contextmanager
def statements(engine) -> Iterator[list[tuple[str, object]]]:
    seen: list[tuple[str, object]] = []

    def record(conn, cursor, statement, parameters, context, executemany) -> None:
        if not statement.lstrip().upper().startswith(("SAVEPOINT", "RELEASE")):
            seen.append((statement, parameters))

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", record)


def _add_refund_requests(api: Api, count: int, start: int = 0) -> None:
    for n in range(start, start + count):
        order = api.shop.order(total="900.00")
        api.data(api.refund(order.order_number, key=f"perf-key-{n:04d}"), 201)


@pytest.mark.parametrize(
    ("path", "who"),
    [
        ("/customers/me/payments?page_size=100", "me"),
        ("/customers/me/orders?page_size=100", "me"),
        ("/customers/me/tickets?page_size=100", "me"),
        ("/refunds?page_size=100", "me"),
        ("/refunds?page_size=100", "agent"),
        ("/tickets?page_size=100", "agent"),
        ("/approvals/pending?page_size=50", "agent"),
    ],
)
def test_a_list_costs_the_same_number_of_queries_however_long_it_is(api, migrated_engine, path, who) -> None:
    headers = getattr(api, who)
    _add_refund_requests(api, 1)
    with statements(migrated_engine) as seen:
        short = len(api.data(api.get(path, headers))["items"])
    one_row = len(seen)

    _add_refund_requests(api, 6, start=1)
    with statements(migrated_engine) as seen:
        long = len(api.data(api.get(path, headers))["items"])

    assert long > short >= 1
    assert len(seen) == one_row, "a query per row has crept back in"


@pytest.mark.parametrize("kind", ["orders", "payments", "refunds", "tickets"])
def test_lookup_by_number_can_use_its_index(api, migrated_engine, kind) -> None:
    order = api.shop.order(total="900.00")
    refund = api.data(api.refund(order.order_number), 201)
    reference = {
        "orders": order.order_number,
        "payments": api.data(api.get("/customers/me/payments"))["items"][0]["transaction_reference"],
        "refunds": refund["refund"]["refund_number"],
        "tickets": api.data(api.post("/tickets", json={
            "subject": "Parcel", "description": "Where is it?", "category": "ORDER"}), 201)["ticket_number"],
    }[kind]

    with statements(migrated_engine) as seen:
        api.data(api.get(f"/{kind}/{reference}", api.agent))
    compared = [m for s, _ in seen for m in re.findall(r"upper\((\w+)\.(\w+)(?:::\w+)?\) = ", s)]
    assert compared, "the lookup no longer compares upper(number)"

    table, column = compared[0]
    with api.shop.factory() as session:
        # The test tables are tiny, so forbid the sequential scan the planner would prefer.
        session.execute(text("SET LOCAL enable_seqscan = off"))
        plan = session.connection().exec_driver_sql(
            f"EXPLAIN SELECT 1 FROM {table} WHERE upper({column}) = %(number)s", {"number": reference.upper()}
        )
        assert "_upper" in str(plan.fetchall())


def test_listing_payments_still_writes_one_audit_row_per_payment(api) -> None:
    for _ in range(3):
        api.shop.order()
    shown = api.data(api.get("/customers/me/payments"))["items"]
    audited = api.shop.query(AuditLog, action="payment.listed")
    assert len(shown) == 3 and len(audited) == 3
    assert all(row.details["request_id"] for row in audited)


def test_a_chat_turn_makes_at_most_three_model_calls(api) -> None:
    order = api.shop.order()
    api.expect("ORDER_TRACKING", order_number=order.order_number)
    assert api.chat(f"Where is my order {order.order_number}?").status_code == 200
    assert sorted(api.brain.kinds()) == ["classification", "reply", "sentiment"]


def test_a_knowledge_question_embeds_the_query_once(api) -> None:
    api.post("/knowledge-base/documents", api.admin, data={"visibility": "PUBLIC"},
             files={"file": ("w.txt", b"Lamps carry a twelve month warranty.", "text/plain")})
    client = api.container.agents.deps.retriever.retriever.embeddings.service._client
    before = embedded_texts(client)
    api.expect("GENERAL_QUERY")
    assert api.chat("What warranty do lamps carry?").status_code == 200
    assert embedded_texts(client) - before == 1


def test_chat_turns_run_on_their_own_pool_and_keep_the_request_id(api_factory, monkeypatch) -> None:
    api = api_factory(chat_max_concurrency=3)
    seen: list[tuple[str, str | None]] = []
    real = chat_service.handle_message

    def spy(*args):
        seen.append((threading.current_thread().name, current_request_id()))
        return real(*args)

    monkeypatch.setattr(chat_service, "handle_message", spy)
    response = api.post("/chat", json={"message": "Hello"}, headers={"X-Request-ID": "perf-trace-0001"})

    assert response.status_code == 200 and api.container.chat_executor._max_workers == 3
    thread, request_id = seen[0]
    assert thread.startswith("chat") and request_id == "perf-trace-0001"
