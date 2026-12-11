# Database Architecture

> **Status (Phase 2):** models, migration, session layer, vector search, seed script and tests are
> **written**. The migration has been generated but **not yet applied**, because the pgvector
> extension is not installed in the local PostgreSQL 18. See [pgvector setup](#pgvector-setup).
> Diagram: [Entity relationship diagram](diagrams/04_database_erd.md)

## 1. Technology

PostgreSQL (single store for relational data and vectors), pgvector, SQLAlchemy 2.0 (typed
`Mapped` models), psycopg 3, Alembic, Pydantic Settings.

## 2. Configuration (`backend/app/database/`)

| File | Responsibility |
|---|---|
| `config.py` | `DATABASE_URL`, `TEST_DATABASE_URL`, pool settings, `EMBEDDING_DIMENSION` |
| `connection.py` | Engine with pooling, pre-ping and connect timeout; health check; pgvector checks |
| `session.py` | `session_scope()` and `get_db()`: commit on success, rollback on error |
| `base.py` | Declarative base, naming convention, mixins, enum helper |
| `seed.py` | Idempotent fictional development data |

URLs must use `postgresql+psycopg://`. Passwords are never logged.

## 3. Tables

All primary keys are UUIDs; timestamps are `timestamptz`; money is `NUMERIC(12,2)`. Status-like
columns are `VARCHAR` with CHECK constraints.

| Table | Purpose | Key constraints |
|---|---|---|
| `users` | Login identities (CUSTOMER, ADMIN, SUPPORT_AGENT) | unique lowercase email |
| `customers` | Customer profile | one per user |
| `products` | Catalogue | price and stock not negative |
| `orders` | Orders | unique `order_number` |
| `payments` | Transactions (no card data) | unique reference; amount > 0; ISO currency |
| `support_tickets` | Support cases | unique number; resolved/closed needs `resolved_at` |
| `conversations` | Chat sessions (`id` is the LangGraph thread id) | |
| `messages` | Chat messages, JSONB `metadata` | |
| `knowledge_documents` | Uploaded documents | unique SHA-256 `file_hash`; `visibility`, version and source (Phase 5) |
| `document_chunks` | Chunks and `vector(768)` embeddings | unique `(document_id, chunk_index)` |
| `escalation_requests` | Human hand-over | closed states need `resolved_at` |
| `agent_execution_logs` | Agent audit trail | |

Phase 6 (migration `c7d2e4f6a1b9`) added four tables, bringing the total to sixteen:

| Table | Purpose | Key constraints |
|---|---|---|
| `order_items` | Product lines of an order | quantity > 0; one line per product |
| `refunds` | Refund requests and their state | one open refund per order; unique idempotency key; `COMPLETED` needs a provider reference |
| `ticket_events` | Append-only ticket history and messages | internal notes are never visible |
| `audit_logs` | Sensitive operations (no foreign keys on purpose) | |

It also added `orders.delivered_at`/`cancelled_at`, approval columns on `escalation_requests` and
the ticket status `ESCALATED`. Relationships, repositories and lifecycles:
[AGENT_TOOLS.md](AGENT_TOOLS.md).

Phase 7 (migration `d4a8f1c3b6e2`) added the nullable `conversations.archived_at`: deleting a
conversation through the API only sets it, so messages and logs are kept.

## 4. Relationships and deletion

user 1–0..1 customer; customer 1–N orders, tickets, conversations, escalations; order 1–N payments;
conversation 1–N messages and logs; ticket 1–N escalations; document 1–N chunks.

- Business history uses `ON DELETE RESTRICT`.
- Only `document_chunks` (derived data) cascade.
- Assigned-agent references use `SET NULL`.

## 5. Vector storage

- Column: `vector(EMBEDDING_DIMENSION)`, default 768 (see [Gemini integration](GEMINI_INTEGRATION.md)).
- Index: HNSW, `vector_cosine_ops`, `m=16`, `ef_construction=64`. Chosen over IVFFlat because it
  needs no training data and gives better recall for this data volume.
- Search: `app.services.vector_search.search_similar_documents(query_embedding, top_k,
  similarity_threshold)`; cosine by default, L2 and inner product available (exact scan).
- Only documents with `ingestion_status = COMPLETED` are searched.
- With a filter, an HNSW index scan can return fewer than `top_k` rows on large tables; revisit
  `hnsw.ef_search` / iterative scans if the corpus grows.

Migration `b5a1c9d2e7f3` (Phase 5) adds document metadata, visibility and versioning, and stores
embeddings inline (`STORAGE PLAIN`) so that the planner uses the HNSW index
([why](RAG_IMPLEMENTATION.md#making-postgresql-use-the-index)). Searching requires pgvector 0.8+.

## pgvector setup

Windows has no official binary, so build from source:

1. Install Visual Studio Build Tools with the C++ workload (done on the current machine).
2. In an x64 Native Tools prompt:
   `set "PGROOT=C:\Program Files\PostgreSQL\18"`, clone
   `https://github.com/pgvector/pgvector.git` at `v0.8.7`, then `nmake /F Makefile.win`.
3. In an **Administrator** PowerShell:
   `powershell -ExecutionPolicy Bypass -File scripts\install_pgvector_windows.ps1 -SourceDir <pgvector folder>`
4. `python scripts/setup_database.py` creates the role and databases (idempotent) and runs
   `CREATE EXTENSION IF NOT EXISTS vector` in both. It prompts for the `postgres` password.

The application role `agentic_app` is not a superuser; only the setup script needs one.

## 6. Commands

```powershell
python scripts/setup_database.py      # once, from the repository root
cd backend
alembic upgrade head                  # apply migrations
alembic current                       # show the applied revision
alembic revision --autogenerate -m "message"   # after model changes; review the file
alembic downgrade -1                  # destructive: drops that revision's objects
cd ..
python scripts/seed_database.py       # fictional data, safe to repeat
cd backend; pytest                    # uses only TEST_DATABASE_URL
```

Run these with the virtual environment activated.

## 7. Testing and security

- Tests refuse to run unless the test database name ends in `_test`; each test is rolled back.
- Database tests skip, with the reason, when PostgreSQL or pgvector is unavailable.
- Credentials come from `.env` (git-ignored). Queries are parameterised through SQLAlchemy.
- Seed accounts have an unusable password marker. Give them a password (stored as an Argon2id
  hash) with `python scripts/manage_users.py set-password <email>`.
