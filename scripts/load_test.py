"""Load test of the API against a bulk database, with a stand-in for Gemini.

Nothing is sent to Google, so no cost: the figures cover this application and PostgreSQL,
not model latency or quality. ``--model-latency-ms`` makes every stand-in model call
wait, to see how the server behaves while it is waiting on a slow model.

The database must exist, be empty, have the vector extension, and have a name ending in
``_perf``; the script refuses anything else.

    set LOAD_TEST_DATABASE_URL=postgresql+psycopg://user:password@host:port/support_perf
    python scripts/load_test.py seed
    python scripts/load_test.py run --users 20 --seconds 30 --output results.json
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import secrets
import statistics
import subprocess
import sys
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
PORT = 8799
BATCH = 5000
TOPICS = ["returns", "refunds", "shipping", "warranty", "payments", "cancellation", "charging", "pairing"]


def database_url() -> str:
    from sqlalchemy.engine import make_url

    url = os.environ.get("LOAD_TEST_DATABASE_URL", "")
    if not url or not (make_url(url).database or "").endswith("_perf"):
        raise SystemExit("Set LOAD_TEST_DATABASE_URL to a database whose name ends in _perf")
    os.environ["DATABASE_URL"] = url
    return url


# ------------------------------------------------------------------------ seed
def seed(scale: float) -> None:
    url = database_url()
    done = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT / "backend",
                          capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(done.stderr[-2000:])

    from sqlalchemy import create_engine, func, insert, select, table, text

    from app import models as m
    from app.core.security import hash_password
    from app.workflows.checkpointing import open_postgres_checkpointer
    from tests.fixtures.rag_fakes import vectorise

    engine = create_engine(url)
    rng = random.Random(2026)
    now = datetime.now(UTC)
    customers = int(5000 * scale)

    def ago(days: int = 365) -> datetime:
        return now - timedelta(seconds=rng.randrange(days * 86400))

    def rows(model: type, items) -> None:
        batch = []
        with engine.begin() as connection:
            for item in items:
                batch.append(item)
                if len(batch) == BATCH:
                    connection.execute(insert(model), batch)
                    batch = []
            if batch:
                connection.execute(insert(model), batch)

    with engine.connect() as connection:
        if connection.scalar(select(func.count()).select_from(m.User)):
            raise SystemExit("The database already has data; use an empty one")

    password = hash_password(secrets.token_urlsafe(24))  # nobody signs in; tokens are minted
    user_ids = [uuid.uuid4() for _ in range(customers)]
    staff = [uuid.uuid4() for _ in range(10)]
    rows(m.User, (
        {"id": uid, "email": f"load{i}@example.test", "hashed_password": password,
         "full_name": f"Load Customer {i}", "role": m.UserRole.CUSTOMER}
        for i, uid in enumerate(user_ids)
    ))
    rows(m.User, (
        {"id": uid, "email": f"staff{i}@example.test", "hashed_password": password,
         "full_name": f"Staff {i}", "role": m.UserRole.ADMIN if i == 0 else m.UserRole.SUPPORT_AGENT}
        for i, uid in enumerate(staff)
    ))
    customer_ids = [uuid.uuid4() for _ in range(customers)]
    rows(m.Customer, ({"id": c, "user_id": u} for c, u in zip(customer_ids, user_ids)))
    products = [uuid.uuid4(), uuid.uuid4()]
    rows(m.Product, [{"id": p, "product_name": "Load Lamp", "price": Decimal("100.00"),
                      "stock_quantity": 10} for p in products])

    orders = [(uuid.uuid4(), rng.choice(customer_ids), f"ORD-L{i:07d}", ago()) for i in range(customers * 20)]
    statuses = list(m.OrderStatus)
    rows(m.Order, (
        {"id": oid, "customer_id": c, "order_number": number, "order_status": rng.choice(statuses),
         "total_amount": Decimal("100.00"), "shipping_address": "1 Load Street", "ordered_at": at}
        for oid, c, number, at in orders
    ))
    rows(m.OrderItem, (
        {"order_id": oid, "product_id": product, "product_name": "Load Lamp", "quantity": 1,
         "unit_price": Decimal("50.00")}
        for oid, *_ in orders for product in products
    ))
    payments = [(uuid.uuid4(), oid, c) for oid, c, _, _ in orders]
    rows(m.Payment, (
        {"id": pid, "order_id": oid, "payment_reference": f"PAY-L{i:07d}", "payment_method": "UPI",
         "payment_status": m.PaymentStatus.COMPLETED, "amount": Decimal("100.00"), "currency": "INR",
         "transaction_date": ago()}
        for i, (pid, oid, _) in enumerate(payments)
    ))

    tickets = [(uuid.uuid4(), rng.choice(customer_ids)) for _ in range(customers * 6)]
    def ticket(i: int, tid: uuid.UUID, c: uuid.UUID) -> dict:
        status = rng.choice(list(m.TicketStatus))
        done = status in (m.TicketStatus.RESOLVED, m.TicketStatus.CLOSED)
        return {"id": tid, "customer_id": c, "ticket_number": f"TCK-L{i:07d}", "subject": "Load ticket",
                "description": "Fictional load-test ticket.", "category": "ORDER", "status": status,
                "priority": rng.choice(list(m.TicketPriority)), "created_at": ago(),
                "resolved_at": now if done else None}

    rows(m.SupportTicket, (ticket(i, tid, c) for i, (tid, c) in enumerate(tickets)))
    rows(m.TicketEvent, (
        {"ticket_id": tid, "event_type": m.TicketEventType.CREATED, "actor_type": m.ActorType.CUSTOMER,
         "new_value": "OPEN"}
        for tid, _ in tickets for _ in range(2)
    ))
    rows(m.EscalationRequest, (
        {"customer_id": c, "ticket_id": tid, "reason": "Load escalation", "requires_approval": True,
         "escalation_status": m.EscalationStatus.PENDING, "created_at": ago(30)}
        for tid, c in tickets[: customers // 2]
    ))
    rows(m.Refund, (
        {"refund_number": f"RFD-L{i:07d}", "order_id": oid, "payment_id": pid, "customer_id": c,
         "amount": Decimal("100.00"), "currency": "INR", "reason_code": m.RefundReason.DEFECTIVE_ITEM,
         "status": rng.choice([m.RefundStatus.APPROVED, m.RefundStatus.REJECTED]),
         "idempotency_key": f"load-{i}"}
        for i, (pid, oid, c) in enumerate(payments[: customers * 2])
    ))

    conversations = [(uuid.uuid4(), rng.choice(customer_ids)) for _ in range(customers * 4)]
    rows(m.Conversation, (
        {"id": cid, "customer_id": c, "conversation_title": "Load conversation", "created_at": ago()}
        for cid, c in conversations
    ))
    rows(m.Message, (
        {"conversation_id": cid, "sender_type": m.SenderType.CUSTOMER if i % 2 == 0 else m.SenderType.AI,
         "message_content": "Fictional load-test message.", "created_at": ago()}
        for cid, _ in conversations for i in range(10)
    ))
    rows(m.AuditLog, (
        {"actor_type": m.ActorType.SYSTEM, "action": "load.seed", "entity_type": "order",
         "entity_id": oid, "outcome": "OK"}
        for oid, *_ in orders
    ))

    documents = [uuid.uuid4() for _ in range(500)]
    rows(m.KnowledgeDocument, (
        {"id": d, "document_name": f"Load document {i}", "original_filename": f"load{i}.txt",
         "file_type": "TXT", "file_hash": f"{i:064d}", "storage_path": f"load/{i}", "uploaded_by": staff[0],
         "ingestion_status": m.IngestionStatus.COMPLETED, "visibility": m.DocumentVisibility.PUBLIC}
        for i, d in enumerate(documents)
    ))

    def chunks():
        words = [f"term{i}" for i in range(3000)]
        for d in documents:
            for index in range(20):
                body = f"{rng.choice(TOPICS)} {rng.choice(TOPICS)} " + " ".join(rng.sample(words, 12))
                yield {"document_id": d, "chunk_index": index, "chunk_content": body,
                       "embedding": vectorise(body), "meta": {"embedding_model": "gemini-embedding-2"}}

    rows(m.DocumentChunk, chunks())
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.execute(text("ANALYZE"))
        for name in ("users", "orders", "order_items", "payments", "support_tickets", "refunds",
                     "escalation_requests", "conversations", "messages", "audit_logs", "document_chunks"):
            print(f"{name:<22}{connection.scalar(select(func.count()).select_from(table(name))):>9}")
    open_postgres_checkpointer(url).close()
    engine.dispose()


# ----------------------------------------------------------------------- serve
def serve(model_latency_ms: int) -> None:
    database_url()
    import uvicorn

    from app.api.dependencies import Container
    from app.core.config import ApiSettings
    from app.database.session import get_session_factory
    from app.main import create_app
    from app.rag.ingestion_service import IngestionService
    from app.rag.retrieval_service import create_retrieval_service
    from app.services.agent_service import AgentService
    from app.tools.toolkit import SupportTools
    from app.workflows.tracing import SqlTraceRecorder
    from tests.fixtures.agent_fakes import FakeBrain, classification, make_deps, reply
    from tests.fixtures.rag_fakes import lexical_embeddings, rag_settings

    class LoadBrain(FakeBrain):
        def generate_content(self, *, model, contents, config):
            if model_latency_ms:
                time.sleep(model_latency_ms / 1000)
            schema = (config.response_json_schema or {}).get("title")
            if schema == "IntentClassification":
                found = re.search(r"ORD-L\d{7}", contents)
                payload = (classification("ORDER_TRACKING", order_number=found.group(0)) if found
                           else classification("GENERAL_QUERY"))
            else:
                self.reply = reply("Here is what our records say.")
                return super().generate_content(model=model, contents=contents, config=config)
            from tests.fixtures import ai_fakes

            return ai_fakes.response(payload)

    settings = ApiSettings(_env_file=None, secret_key=os.environ["SECRET_KEY"], rate_limit_enabled=False,
                           log_level="WARNING")
    rag = rag_settings(ROOT / "knowledge_base" / "_load_unused")
    embeddings, _ = lexical_embeddings()
    retrieval = create_retrieval_service(settings=rag, embeddings=embeddings)
    deps = make_deps(LoadBrain(), retriever=retrieval)
    deps.tools = SupportTools.create()
    container = Container(
        settings, agents=AgentService(deps, trace_recorder=SqlTraceRecorder(lambda: get_session_factory()())),
        ingestion=lambda: IngestionService(None, embeddings, rag), retrieval=lambda: retrieval,
        rag_settings=rag,
    )
    uvicorn.run(create_app(settings, container), host="127.0.0.1", port=PORT, access_log=False,
                log_level="warning")


# ------------------------------------------------------------------------- run
def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def load_identities(url: str, count: int, secret: str) -> tuple[list[dict], dict]:
    from sqlalchemy import create_engine, text

    from app.core.config import ApiSettings
    from app.core.security import create_access_token

    settings = ApiSettings(_env_file=None, secret_key=secret)
    engine = create_engine(url)
    people = []
    with engine.connect() as connection:
        picked = connection.execute(text(
            "SELECT c.id, c.user_id FROM customers c WHERE EXISTS (SELECT 1 FROM orders o WHERE "
            "o.customer_id = c.id) AND EXISTS (SELECT 1 FROM conversations v WHERE v.customer_id = c.id) "
            "AND EXISTS (SELECT 1 FROM support_tickets t WHERE t.customer_id = c.id) "
            "ORDER BY md5(c.id::text) LIMIT :n"), {"n": count}).all()
        for customer_id, user_id in picked:
            def column(query: str) -> list[str]:
                return [str(v) for v in connection.scalars(text(query), {"c": customer_id})]

            people.append({
                "headers": {"Authorization": f"Bearer {create_access_token(user_id, settings)}"},
                "orders": column("SELECT order_number FROM orders WHERE customer_id = :c LIMIT 10"),
                "tickets": column("SELECT ticket_number FROM support_tickets WHERE customer_id = :c LIMIT 10"),
                "conversations": column("SELECT id FROM conversations WHERE customer_id = :c LIMIT 10"),
            })
        admin = connection.scalar(text("SELECT id FROM users WHERE role = 'ADMIN' LIMIT 1"))
    engine.dispose()
    return people, {"Authorization": f"Bearer {create_access_token(admin, settings)}"}


def scenarios(staff: dict) -> dict:
    """name -> one user action: a list of (method, path, headers, json)."""
    def get(path: str, headers: dict):
        return ("GET", f"/api/v1{path}", headers, None)

    return {
        "chat": lambda p, r: [("POST", "/api/v1/chat", p["headers"], {"message": (
            f"Where is my order {r.choice(p['orders'])}?" if r.random() < 0.5
            else f"What is your policy on {r.choice(TOPICS)}?")})],
        "customer_dashboard": lambda p, r: [
            get(path, p["headers"]) for path in (
                "/customers/me", "/customers/me/orders?page_size=100", "/customers/me/payments?page_size=100",
                "/customers/me/tickets?page_size=100", "/refunds?page_size=100")
        ],
        "conversation_history": lambda p, r: [
            get("/conversations?page_size=50", p["headers"]),
            get(f"/conversations/{r.choice(p['conversations'])}/messages?page_size=100", p["headers"]),
        ],
        "order_lookup": lambda p, r: [get(f"/orders/{r.choice(p['orders'])}", p["headers"])],
        "ticket_retrieval": lambda p, r: [get(f"/tickets/{r.choice(p['tickets'])}", p["headers"])],
        "knowledge_search": lambda p, r: [("POST", "/api/v1/knowledge-base/search", staff,
                                           {"query": f"{r.choice(TOPICS)} {r.choice(TOPICS)}"})],
        "staff_queues": lambda p, r: [get("/approvals/pending?page_size=50", staff),
                                      get("/tickets?page_size=100", staff)],
    }


def drive(name: str, action, people: list[dict], users: int, seconds: float, server) -> dict:
    import httpx
    import psutil

    durations: list[float] = []
    errors: dict[str, int] = {}
    cpu: list[float] = []
    memory: list[float] = []
    lock = threading.Lock()
    stop = time.monotonic() + seconds

    def user(index: int) -> None:
        rng = random.Random(index)
        with httpx.Client(base_url=f"http://127.0.0.1:{PORT}", timeout=60) as client:
            while time.monotonic() < stop:
                person = rng.choice(people)
                for method, path, headers, body in action(person, rng):
                    started = time.perf_counter()
                    try:
                        status = client.request(method, path, headers=headers, json=body).status_code
                        problem = None if status < 400 else str(status)
                    except httpx.HTTPError as exc:
                        problem = type(exc).__name__
                    elapsed = (time.perf_counter() - started) * 1000
                    with lock:
                        durations.append(elapsed)
                        if problem:
                            errors[problem] = errors.get(problem, 0) + 1

    process = psutil.Process(server.pid)
    processes = [process, *process.children(recursive=True)]
    for p in processes:
        p.cpu_percent()
    threads = [threading.Thread(target=user, args=(i,)) for i in range(users)]
    began = time.monotonic()
    for thread in threads:
        thread.start()
    while any(t.is_alive() for t in threads):
        time.sleep(0.5)
        cpu.append(sum(p.cpu_percent() for p in processes))
        memory.append(sum(p.memory_info().rss for p in processes) / 1_048_576)
    elapsed = time.monotonic() - began
    return {
        "scenario": name, "users": users, "requests": len(durations),
        "throughput_rps": round(len(durations) / elapsed, 1),
        "avg_ms": round(statistics.fmean(durations), 1), "median_ms": round(statistics.median(durations), 1),
        "p95_ms": round(percentile(durations, 0.95), 1), "p99_ms": round(percentile(durations, 0.99), 1),
        "error_rate": round(sum(errors.values()) / len(durations), 4), "errors": errors,
        "server_cpu_percent_avg": round(statistics.fmean(cpu), 1) if cpu else None,
        "server_memory_mb_max": round(max(memory), 1) if memory else None,
    }


def run(args: argparse.Namespace) -> None:
    url = database_url()
    secret = secrets.token_urlsafe(48)
    env = os.environ | {"SECRET_KEY": secret, "LOAD_TEST_DATABASE_URL": url, "GEMINI_API_KEY": ""}
    import httpx

    log = open(args.server_log, "w", encoding="utf-8") if args.server_log else subprocess.DEVNULL
    server = subprocess.Popen(
        [sys.executable, __file__, "serve", "--model-latency-ms", str(args.model_latency_ms)],
        env=env, stdout=log, stderr=subprocess.STDOUT,
    )
    try:
        for _ in range(120):
            try:
                httpx.get(f"http://127.0.0.1:{PORT}/health/live", timeout=2)
                break
            except httpx.HTTPError:
                time.sleep(0.5)
        else:
            raise SystemExit("The server did not start")
        people, staff = load_identities(url, 200, secret)
        wanted = args.scenarios.split(",") if args.scenarios else None
        results = []
        for name, action in scenarios(staff).items():
            if wanted and name not in wanted:
                continue
            result = drive(name, action, people, args.users, args.seconds, server)
            results.append(result)
            print("{scenario:<22} {requests:>6} req {throughput_rps:>7} rps  avg {avg_ms:>7}  "
                  "p50 {median_ms:>7}  p95 {p95_ms:>7}  p99 {p99_ms:>7} ms  errors {error_rate}  "
                  "cpu {server_cpu_percent_avg}%  mem {server_memory_mb_max} MB".format(**result), flush=True)
    finally:
        server.terminate()
        server.wait(timeout=30)
    if args.output:
        Path(args.output).write_text(json.dumps({
            "users": args.users, "seconds_per_scenario": args.seconds,
            "model_latency_ms": args.model_latency_ms, "results": results,
        }, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("seed").add_argument("--scale", type=float, default=1.0)
    commands.add_parser("serve").add_argument("--model-latency-ms", type=int, default=0)
    runner = commands.add_parser("run")
    runner.add_argument("--users", type=int, default=20)
    runner.add_argument("--seconds", type=float, default=30)
    runner.add_argument("--model-latency-ms", type=int, default=0)
    runner.add_argument("--scenarios", help="comma-separated; default all")
    runner.add_argument("--output")
    runner.add_argument("--server-log")
    args = parser.parse_args()
    if args.command == "seed":
        seed(args.scale)
    elif args.command == "serve":
        serve(args.model_latency_ms)
    else:
        run(args)


if __name__ == "__main__":
    main()
