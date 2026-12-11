# FastAPI Backend

> **Status (Phase 7):** implemented and tested against a real PostgreSQL + pgvector database
> with a mocked Gemini model. No live Gemini call has been made. The web interface is described
> in [FRONTEND.md](FRONTEND.md). This describes the API itself; containers, TLS and CI are in [DEPLOYMENT.md](DEPLOYMENT.md).

Contents: [Architecture](#1-architecture) · [Setup and startup](#2-setup-and-startup) ·
[Configuration](#3-configuration) · [Authentication](#4-authentication) ·
[Authorization](#5-authorization-rules) · [Conventions](#6-conventions) ·
[Endpoints](#7-endpoints) · [Examples](#8-example-requests) · [Tests](#9-tests) ·
[Known limitations](#10-known-limitations)

## 1. Architecture

The API is a thin HTTP layer over what Phases 2-6 built. Route handlers authenticate the
caller, validate input and call a tool or service. Business rules stay where they were.

```mermaid
flowchart TD
    C[Client] --> M[Middleware: request id and log, CORS, body limit]
    M --> D[Dependencies: token, role, rate limit]
    D --> R[Routes under /api/v1]
    R --> S[API services: auth, chat, review, knowledge, health]
    R --> T[Phase 6 tools and business services]
    S --> T
    S --> G[AgentService: LangGraph workflow]
    R --> K[Phase 5 ingestion and retrieval]
    T --> P[(PostgreSQL + pgvector)]
    G --> T
    G --> P
    K --> P
```

| Path (under `backend/app/`) | Role |
|---|---|
| `main.py` | Application factory: middleware, routers, error handlers, OpenAPI |
| `api/routes/` | One router per resource |
| `api/dependencies/` | Shared services (`Container`), the caller (`Principal`), roles, paging |
| `api/errors.py` | One error format and the mapping from application errors to HTTP |
| `schemas/api.py` | Request and response models |
| `middleware/` | Request context and logging, body size limit, rate limiter |
| `core/config.py`, `core/security.py` | API settings; password hashing and tokens |
| `services/{auth,chat,review,knowledge,health}_service.py` | Logic that is specific to the API |

- Request models reject unknown fields. Response models filter output: an undeclared field is
  never returned.
- The caller becomes the Phase 6 `Actor`, so ownership is checked in the tool layer for the
  API and the agents alike.
- `POST /chat` runs the existing LangGraph workflow. Approvals resume the paused thread from
  the PostgreSQL checkpointer, also after a restart.

## 2. Setup and startup

From the repository root, with the virtual environment active:

```powershell
python -m pip install -r backend/requirements.txt

# 1. Database (needs pgvector: see DATABASE_ARCHITECTURE.md)
python scripts/setup_database.py          # first time only
cd backend; alembic upgrade head; cd ..   # includes the Phase 7 migration d4a8f1c3b6e2
python scripts/setup_checkpointer.py      # LangGraph checkpoint tables
python scripts/seed_database.py           # optional fictional data

# 2. Put a signing key into SECRET_KEY in .env (the API will not start without one)
python -c "import secrets; print(secrets.token_urlsafe(64))"

# 3. Give accounts a password (seeded accounts have none; there is no self-registration)
python scripts/manage_users.py set-password karthik.iyer@example.com   # a customer
python scripts/manage_users.py set-password agent@example.com          # support agent
python scripts/manage_users.py set-password admin@example.com          # administrator
# a new account instead:
python scripts/manage_users.py create new.agent@example.com --name "New Agent" --role SUPPORT_AGENT

# 4. Start
cd backend
uvicorn app.main:app --reload             # development, http://127.0.0.1:8000
python -m app.main                        # uses BACKEND_HOST and BACKEND_PORT
```

Run **one worker process** (see [limitations](#10-known-limitations)).

Check it with `GET /health/ready`. A `200` means PostgreSQL, pgvector and the schema are in
order; `503` names the failing part. `ai_service: not_configured` does not make it unready:
record endpoints work without Gemini, chat hands the customer to staff, and knowledge-base
search and upload fail.

### Swagger documentation

| URL | What |
|---|---|
| `/docs` | Swagger UI. Press **Authorize**, enter email and password |
| `/redoc` | ReDoc |
| `/openapi.json` | OpenAPI schema |

All three are on by default, and off when `APP_ENV=production`. `API_DOCS_ENABLED` overrides
that either way. Swagger UI and ReDoc load their scripts from a public CDN, so they need
internet access.

## 3. Configuration

Variables are read from the environment or the root `.env` (never commit it). Database,
Gemini, RAG, agent and business-rule variables are described in
[`.env.example`](../.env.example). The API adds these:

| Variable | Default | Meaning |
|---|---|---|
| `SECRET_KEY` | none, required | JWT signing key, at least 32 characters |
| `JWT_ALGORITHM` | `HS256` | `HS256`, `HS384` or `HS512` |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `30` | Token lifetime (1-1440) |
| `JWT_ISSUER` | `agentic-support-api` | Required `iss` claim |
| `APP_ENV` | `development` | `production` hides the docs and [refuses unsafe settings](ENVIRONMENT_SETUP.md#4-checks-at-start-up) |
| `TRUSTED_HOSTS` | any | Accepted `Host` names, comma-separated (localhost always) |
| `BACKEND_HOST`, `BACKEND_PORT` | `127.0.0.1`, `8000` | Used by `python -m app.main` |
| `CORS_ORIGINS` | none | Comma-separated browser origins |
| `API_DOCS_ENABLED` | by `APP_ENV` | Swagger, ReDoc, OpenAPI |
| `MAX_REQUEST_BYTES` | `65536` | Body limit, except uploads |
| `CHAT_TIMEOUT_SECONDS` | `120` | After this, chat answers `504` |
| `CHAT_MAX_CONCURRENCY` | `40` | Chat turns running at once; further ones wait |
| `UPLOAD_ALLOWED_TYPES` | `pdf,docx,txt,md,csv` | Subset of these |
| `RAG_MAX_FILE_MB` | `10` | Upload size limit |
| `LOG_LEVEL`, `LOG_FORMAT` | `INFO`, `json` | `json` or `text` |
| `RATE_LIMIT_ENABLED` | `True` | |
| `RATE_LIMIT_LOGIN_PER_MINUTE` | `10` | Per client address and per email |
| `RATE_LIMIT_CHAT_PER_MINUTE` | `20` | Per user |
| `RATE_LIMIT_WRITE_PER_MINUTE` | `30` | Per user: other changes and knowledge search |
| `RATE_LIMIT_UPLOAD_PER_MINUTE` | `10` | Per user |

Refund business rules (`REFUND_*`, `PAYMENT_*`, `TICKET_*`, `APPROVAL_EXPIRY_HOURS`) are
listed in [AGENT_TOOLS.md](AGENT_TOOLS.md#7-business-rules). They are development defaults,
not company policy.

## 4. Authentication

- `POST /api/v1/auth/login` takes form fields `username` (the email) and `password` (OAuth2
  password flow) and returns `{access_token, token_type, expires_in}`.
- Send `Authorization: Bearer <access_token>` on every other `/api/v1` request.
- Passwords are hashed with Argon2id; 10 to 128 characters. A wrong email and a wrong password
  give the same answer, and failures are written to the audit log.
- The token holds only the user id. Role and active state are read from the database on every
  request, so deactivating or demoting a user takes effect at once.
- There are no refresh tokens or logout. A password change does not revoke tokens already
  issued; they expire on their own.

## 5. Authorization rules

| Action | CUSTOMER | SUPPORT_AGENT | ADMIN |
|---|:-:|:-:|:-:|
| Chat; start a conversation; request a refund | yes | no | no |
| Read orders, payments, refunds, tickets, conversations | own only | all | all |
| Open a ticket | for self | for a named customer | for a named customer |
| Add a ticket message; escalate | own tickets | yes | yes |
| Update a ticket; internal notes; customer lookup | no | yes | yes |
| Approve or reject refunds and approvals | no | yes | yes |
| Delete (archive) a conversation | own | no | yes |
| Knowledge base: list, read, search | no | yes | yes |
| Knowledge base: upload, delete | no | no | yes |

- A customer's identity always comes from the token. Sending `customer_id` to create a ticket
  is refused (`403`).
- Another customer's record is reported as `404`, so its existence is not revealed.
- Staff-only fields (internal notes, risk flags, refund evaluation, decision notes, a ticket's
  `updated_at`) are absent from customer responses.

## 6. Conventions

**Envelope.** Successful `/api/v1` responses:

```json
{"success": true, "message": "Request processed successfully", "data": {}, "error": null}
```

Errors:

```json
{"success": false, "message": "Order not found", "data": null,
 "error": {"code": "RESOURCE_NOT_FOUND"}}
```

Not wrapped: the chat reply, the token response (OAuth2 format) and `/health` probes.

| Status | `error.code` | When |
|---|---|---|
| 401 | `UNAUTHENTICATED` | Missing, invalid or expired token; wrong credentials |
| 403 | `FORBIDDEN` | Role not allowed |
| 404 | `RESOURCE_NOT_FOUND` | Unknown record, or not yours |
| 409 | `CONFLICT`, `REFUND_NOT_ALLOWED` | Already decided, invalid status change, expired approval, refund rules |
| 413 / 415 | `PAYLOAD_TOO_LARGE` / `UNSUPPORTED_MEDIA_TYPE` | Body or file limit |
| 422 | `VALIDATION_ERROR`, `INVALID_DOCUMENT` | `details` lists field and reason, never the value |
| 429 | `RATE_LIMITED` | See the `Retry-After` header |
| 500 | `INTERNAL_ERROR` | Unexpected failure; find it in the log by request id |
| 502 | `INGESTION_FAILED` | The uploaded document could not be processed |
| 503 | `SERVICE_UNAVAILABLE` | Database, checkpointer or Gemini unavailable |
| 504 | `TIMEOUT` | Chat took too long (the turn keeps running) |

**Lists** take `page` (default 1), `page_size` (default 20, max 100) and `order` (`asc` or
`desc`, by creation time) and return `{items, page, page_size, total}`.

**Identifiers.** Orders, payments, refunds and tickets accept a UUID or the business number
(`ORD-…`, `PAY-…`, `RFD-…`, `TCK-…`). Conversations, approvals and documents use UUIDs.

**Request id.** Every response has `X-Request-ID` (you may send your own, 8-64 safe
characters). The request log holds method, route template, status and duration: no headers,
query strings, bodies or identifiers from the path.

**Money.** Amounts are strings (`"4298.00"`). Nothing here moves money: `APPROVED` means
authorised, and `money_returned` stays `false` until a payment provider confirms it. No
provider is connected.

## 7. Endpoints

All paths except health start with `/api/v1`. "Staff" means support agent or administrator.

| Method and path | Who | Purpose |
|---|---|---|
| `GET /health` | anyone | Overall status and checks |
| `GET /health/live` | anyone | Process is running |
| `GET /health/ready` | anyone | `200` or `503` |
| `POST /auth/login` | anyone | Get a token |
| `GET /auth/me` | signed in | Own account |
| `POST /auth/password` | signed in | Change password |
| `POST /chat` | customer | One turn with the assistant |
| `POST /conversations` | customer | Start a conversation |
| `GET /conversations` | signed in | List (`customer_id`, `include_archived` for staff) |
| `GET /conversations/{conversation_id}` | owner, staff | One conversation |
| `GET /conversations/{conversation_id}/messages` | owner, staff | Messages, oldest first |
| `DELETE /conversations/{conversation_id}` | owner, admin | Archive; records are kept |
| `GET /customers/me` | customer | Profile (email and phone masked) |
| `GET /customers/me/orders` | customer | Own orders |
| `GET /customers/me/payments` | customer | Own payments, masked, newest first |
| `GET /customers/me/tickets` | customer | Own tickets |
| `GET /customers/{customer_id}` | staff | Customer lookup |
| `GET /orders/{order_id}` | owner, staff | Order with items and delivery details |
| `GET /payments/{payment_id}` | owner, staff | Masked payment |
| `POST /refunds` | customer | Request a refund (`Idempotency-Key` header) |
| `GET /refunds` | signed in | List (`status`, `customer_id`) |
| `GET /refunds/{refund_id}` | owner, staff | One request |
| `POST /refunds/{refund_id}/approve` | staff | Approve with a reason |
| `POST /refunds/{refund_id}/reject` | staff | Reject with a reason |
| `POST /tickets` | signed in | Open a ticket |
| `GET /tickets` | signed in | List (`status`, `customer_id`) |
| `GET /tickets/{ticket_id}` | owner, staff | Ticket and history |
| `PATCH /tickets/{ticket_id}` | staff | Status, priority, assignment, note |
| `POST /tickets/{ticket_id}/messages` | owner, staff | Message, or internal note (staff) |
| `POST /tickets/{ticket_id}/escalate` | owner, staff | Escalate |
| `GET /approvals/pending` | staff | Waiting decisions, oldest first |
| `GET /approvals/{approval_id}` | staff | Request with context |
| `POST /approvals/{approval_id}/approve` | staff | Approve and resume |
| `POST /approvals/{approval_id}/reject` | staff | Reject and resume |
| `POST /knowledge-base/documents` | admin | Upload (multipart) |
| `GET /knowledge-base/documents` | staff | List (`include_history`) |
| `GET /knowledge-base/documents/{document_id}` | staff | One document |
| `DELETE /knowledge-base/documents/{document_id}` | admin | Remove document, chunks and file |
| `POST /knowledge-base/search` | staff | Search passages |

### Chat

Request `{"message": "...", "conversation_id": null}`. Omit the id to start a conversation and
send it back to continue.

| `status` | Meaning |
|---|---|
| `completed` | Answered |
| `needs_clarification` | The assistant asked a question |
| `escalated` | Handed to staff; see `ticket_number` |
| `awaiting_approval` | Paused until staff decide |
| `failed` | The turn failed; the message says so in safe words (HTTP is still 200) |

### Refund requests

`201` a request was recorded · `200` this `Idempotency-Key` was already used (the original is
returned, even if the body differs) · `202` no refund record yet, staff must check the order ·
`409 REFUND_NOT_ALLOWED` the rules block it (`error.details` lists why).

A request that needs a decision opens a ticket and an approval. Customers cannot decide it.

### Approvals

A decision records who, when and why. It can be made once. If the request paused a
conversation, that conversation (and only that one) resumes, and `workflow.resumed` is `true`.
An approval older than `APPROVAL_EXPIRY_HOURS` (default 168) can only be rejected.

## 8. Example requests

Windows PowerShell, with the server running and the seeded accounts:

```powershell
$api = "http://127.0.0.1:8000/api/v1"

function Connect-Support($email) {
    $password = (Get-Credential -UserName $email -Message "API password").GetNetworkCredential().Password
    $token = Invoke-RestMethod "$api/auth/login" -Method Post -Body @{ username = $email; password = $password }
    @{ Authorization = "Bearer $($token.access_token)" }
}

$customer = Connect-Support "karthik.iyer@example.com"

# Records
Invoke-RestMethod "$api/customers/me/orders" -Headers $customer
Invoke-RestMethod "$api/orders/ORD-2026-1010" -Headers $customer

# Chat
$reply = Invoke-RestMethod "$api/chat" -Method Post -Headers $customer `
    -ContentType "application/json" -Body '{"message": "Where is my order ORD-2026-1010?"}'
$reply.message

# Refund request
$headers = $customer + @{ "Idempotency-Key" = [guid]::NewGuid().ToString() }
$refund = Invoke-RestMethod "$api/refunds" -Method Post -Headers $headers -ContentType "application/json" `
    -Body '{"order_number": "ORD-2026-1010", "reason_code": "CHANGED_MIND", "reason_text": "Ordered by mistake"}'

# Staff decision
$agent = Connect-Support "agent@example.com"
Invoke-RestMethod "$api/approvals/pending" -Headers $agent
Invoke-RestMethod "$api/refunds/$($refund.data.refund.refund_number)/approve" -Method Post -Headers $agent `
    -ContentType "application/json" -Body '{"reason": "Not yet shipped"}'
```

Uploading a document (administrator):

```powershell
$admin = Connect-Support "admin@example.com"
curl.exe -H "Authorization: $($admin.Authorization)" -F "file=@returns-policy.pdf" `
    -F "category=policy" -F "visibility=PUBLIC" "$api/knowledge-base/documents"
```

A recorded refund (`201`):

```json
{"success": true,
 "message": "Refund request recorded. No money has been returned yet.",
 "data": {"created": true,
          "refund": {"refund_id": "e7e4f98d-e50a-44c7-a8b5-cad7a999643c",
                     "refund_number": "RFD-2026-C5A18542", "order_number": "ORD-2026-1010",
                     "status": "PENDING_APPROVAL", "amount": "4298.00", "currency": "INR",
                     "reason_code": "CHANGED_MIND",
                     "requested_at": "2026-12-08T10:11:50.199734+05:30",
                     "decided_at": null, "money_returned": false},
          "ticket_number": "TCK-2026-5FC29712"},
 "error": null}
```

A second request for the same order (`409`):

```json
{"success": false,
 "message": "A refund request (RFD-2026-C5A18542) for this order is already open",
 "data": null,
 "error": {"code": "REFUND_NOT_ALLOWED",
           "details": [{"code": "REFUND_ALREADY_OPEN",
                        "message": "A refund request (RFD-2026-C5A18542) for this order is already open"}]}}
```

## 9. Tests

```powershell
cd backend
pytest                    # everything that needs no live API
pytest tests/api          # the API tests only; see TESTING.md
```

Most API tests need `TEST_DATABASE_URL` pointing to an isolated PostgreSQL database with
pgvector, and are skipped otherwise. Never point it at a database with real data: tests
create and drop tables. Gemini is replaced by a fake.

| File | Covers |
|---|---|
| `test_api_platform.py` | Settings, errors, headers, logging, body and rate limits, health, OpenAPI |
| `test_api_auth.py` | Passwords, tokens, roles, ownership |
| `test_api_records.py` | Customers, orders, payments, refunds, tickets, paging |
| `test_api_chat.py` | Chat, conversations, approvals, resume after a restart |
| `test_api_knowledge.py` | Upload, list, search, delete, file limits |
| `test_frontend_contract.py` | Every frontend call exists in OpenAPI; shared constants match |
| `test_frontend_integration.py` | Frontend pages against this API, a database and the workflow |

## 10. Known limitations

**Operation**
- One worker process only: conversation locks and rate limits are held in memory.
- No TLS of its own (use the proxy in [DEPLOYMENT.md](DEPLOYMENT.md)). Behind a proxy or the
  frontend, the login limit is per browser only if that peer is in `FORWARDED_ALLOW_IPS`.
- The request body is read (up to its limit) before the token is checked.

**Accounts**
- No self-registration, refresh tokens, logout or token revocation.
- No per-agent permissions and no approval limit by amount: any support agent can approve any
  amount.

**Behaviour**
- Chat has no idempotency key. After a `504`, read the messages before sending again.
- Refunds submitted through `POST /refunds` retrieve no policy passage, so with the default
  `REFUND_AUTO_APPROVAL_REQUIRES_POLICY=True` they are never auto-approved.
- Staff cannot create a refund request for a customer.
- Upload ingestion runs inside the request. Replacing, re-ingesting and changing the
  visibility of a document are not in the API (`IngestionService` has them, and
  `scripts/ingest_documents.py --update-visibility` changes visibility).
- Archived conversations and checkpoints are kept; there is no retention policy.
- Nothing notifies staff of new tickets or approvals; they must poll the queue.

**Not verified**
- No live Gemini call, so real answer quality and response times are unknown.
- No payment provider: refunds never reach `COMPLETED`.
- No penetration testing. Load figures are from a stand-in model ([report](../reports/performance_report.md)).
