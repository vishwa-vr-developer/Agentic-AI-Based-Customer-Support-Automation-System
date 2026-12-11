# Streamlit Frontend

The web interface for customers, support agents and administrators (Phase 8). It is a client of
the [FastAPI backend](API.md) and nothing else: no database connection, no LangGraph, no Gemini
and no business rules. A test fails if the frontend imports any of those
(`backend/tests/frontend/test_frontend_contract.py`).

Run locally it is bound to `127.0.0.1` without TLS; for production see [DEPLOYMENT.md](DEPLOYMENT.md).

## 1. Architecture

```
Browser <-> Streamlit server (frontend/) --HTTP + JWT--> FastAPI (backend/) --> LangGraph, PostgreSQL
```

The browser talks only to Streamlit. The API is called from the Streamlit server process, so no
CORS entry is needed and the access token never reaches the browser.

```
frontend/
├── app.py                # entry point: page config, session check, navigation
├── navigation.py         # which pages each role gets
├── config.py             # settings (environment, Streamlit secrets, root .env)
├── api/client.py         # the only network code: token, timeouts, errors
├── api/endpoints.py      # one method per backend endpoint used
├── auth/session.py       # sign in, sign out, expiry, role check
├── views/                # one module per page
├── components/           # messages, submit-once actions, layout, tables, ticket history
├── utils/                # per-session cache, constants, formatting and escaping
├── styles/main.css
├── .streamlit/config.toml
├── requirements.txt
└── tests/
```

The page modules are in `views/`, not `pages/`: Streamlit publishes a `pages/` folder
automatically, which would bypass the role-based navigation.

## 2. Pages

| Page | Roles | What it does |
|---|---|---|
| Sign in | everyone | Email and password. There is no registration page (the backend has none) |
| Dashboard | customer | Order, ticket and refund counts, recent orders, recent conversations, profile |
| AI Support Chat | customer | New and earlier conversations with the backend's agent workflow. Shows sources, next steps, ticket number, escalation and "waiting for approval" |
| My Orders | customer | Order list with payment status; items, delivery, tracking and payment attempts of one order |
| My Payments | customer | Payment records with masked method |
| My Refunds | customer | Refund history and a request form. The backend decides eligibility. No approval controls |
| My Support Tickets | customer | List, create, read history, reply. Internal notes are not sent to customers |
| Support Dashboard | agent, admin | Open, assigned, escalated, high-priority and urgent tickets, pending approvals, recently changed tickets |
| Ticket Management | agent, admin | Search and filter; status, priority and assignment; reply, internal note, escalate |
| Human Approvals | agent, admin | Pending requests with case details; approve or reject with a reason and a confirmation step; decisions already made |
| Knowledge Base | agent, admin | List, details, ingestion status, search. Upload and delete for admins only |
| Admin Dashboard | admin | Ticket, refund, approval and document counts, service status, newest tickets |
| Settings | everyone | Account details, change password, service status, sign out |

"Approved" is never presented as "paid": a refund counts as paid only when the backend reports
`money_returned`.

## 3. Authentication flow

1. The sign-in form posts to `/api/v1/auth/login`, then reads `/api/v1/auth/me`.
2. The token, its expiry time and the user are kept in `st.session_state`, which is memory in the
   Streamlit server belonging to one browser tab. The token is not written to the page, a cookie,
   the URL, a log or disk.
3. Everything from a previous user is cleared at sign-in and sign-out.
4. The session ends when the token's lifetime has passed, or when any signed-in request gets
   `401` (for example a deactivated account). The sign-in page then says why.
5. Signing out discards the token. The backend has no revocation, so a token stays valid until it
   expires.

Reloading the browser tab starts a new Streamlit session and therefore signs the user out.

## 4. Role-based navigation

`navigation.py` maps `CUSTOMER`, `SUPPORT_AGENT` and `ADMIN` to their pages, and each page calls
`session.require(...)` again. This only keeps the interface tidy. **Authorization is enforced by
the backend** on every request, from the role stored in the database.

## 5. API integration

All paths are under `/api/v1` except health. Details of each endpoint: [API.md](API.md).

| Page | Endpoints |
|---|---|
| Sign in, Settings | `POST /auth/login`, `GET /auth/me`, `POST /auth/password`, `GET /health` |
| Dashboard | `GET /customers/me`, `/customers/me/orders`, `/customers/me/tickets`, `/refunds`, `/conversations` |
| Chat | `POST /chat`, `GET` and `POST /conversations`, `GET /conversations/{id}`, `/conversations/{id}/messages` |
| Orders, Payments | `GET /customers/me/orders`, `/orders/{ref}`, `/customers/me/payments` |
| Refunds | `GET /refunds`, `POST /refunds` (with `Idempotency-Key`), `GET /customers/me/orders` |
| My Tickets | `GET /customers/me/tickets`, `GET /tickets/{ref}`, `POST /tickets`, `/tickets/{ref}/messages` |
| Staff tickets | `GET /tickets`, `GET` and `PATCH /tickets/{ref}`, `POST .../messages`, `.../escalate`, `GET /customers/{id}` |
| Approvals | `GET /approvals/pending`, `/approvals/{id}`, `POST /approvals/{id}/approve` and `/reject`, `GET /refunds`, `/customers/{id}` |
| Knowledge Base | `GET`, `POST`, `DELETE /knowledge-base/documents`, `POST /knowledge-base/search` |
| Admin Dashboard | `GET /tickets`, `/refunds`, `/approvals/pending`, `/knowledge-base/documents`, `/health` |

### Behaviour

- **Errors.** Every failure becomes a message in plain words; stack traces and internal addresses
  are not shown. Validation errors name the field, `429` says when to retry, `500` shows the
  request id.
- **No double submission.** A button queues its action and is disabled while it runs.
- **Lost replies.** If a write times out, the interface says the outcome is unknown instead of
  reporting success or failure, and does not retry by itself. A refund request sent again with
  the same contents reuses its `Idempotency-Key`, so it is recorded once.
- **Caching.** Reads are cached for 30 seconds per user session, never shared between users. Any
  write clears the cache; **Refresh** does it on demand.
- **Untrusted text.** Messages, tickets and documents are escaped, so they cannot add markup,
  images or links to a page.

### Backend changes made for the frontend

| Change | Reason |
|---|---|
| New `GET /api/v1/customers/me/payments` | There was no way to list a customer's payments |
| `updated_at` on tickets in staff responses | Ticket management shows when a case last changed |

### Missing backend endpoints

These are shown as unavailable or worked around; no figures are invented.

| Missing | Effect in the interface |
|---|---|
| Total number of customers | Admin Dashboard says it is not available |
| Recent agent activity (execution logs) | Admin Dashboard says it is not available |
| List of decided approvals | "Decided" shows this session's decisions and recently decided refunds |
| Staff directory | Other agents appear as a short id; a ticket can be assigned to yourself or the least busy agent only |
| Ticket filters for priority, assignee and text | Applied in the frontend to the newest 500 tickets |
| Registration | Accounts are created with `scripts/manage_users.py` |
| Streaming chat replies | A spinner is shown until the whole reply arrives |
| Upload limits | Set in the frontend configuration to match the backend |

## 6. Configuration

Read from environment variables, then Streamlit secrets (`frontend/.streamlit/secrets.toml`,
git-ignored), then the root `.env`. Only these names are read; the backend's keys, passwords and
database URL in the same file are not loaded.

| Variable | Default | Meaning |
|---|---|---|
| `BACKEND_API_URL` | `http://127.0.0.1:8000` | Address of the API. Use `https://` for another machine |
| `API_TIMEOUT_SECONDS` | `20` | Ordinary requests |
| `API_CHAT_TIMEOUT_SECONDS` | `130` | Chat and approval decisions; keep above `CHAT_TIMEOUT_SECONDS` |
| `API_UPLOAD_TIMEOUT_SECONDS` | `180` | Uploads, which are processed before the reply |
| `UPLOAD_ALLOWED_TYPES` | `pdf,docx,txt,md,csv` | Checked before upload; the backend checks again |
| `RAG_MAX_FILE_MB` | `10` | Checked before upload; the backend checks again |

The address, port (`8501`), upload size and theme are in `frontend/.streamlit/config.toml`.
`maxUploadSize` there must match `RAG_MAX_FILE_MB`.

## 7. Starting the application

Install once, from the repository root with the virtual environment active.
`backend/requirements.txt` includes the frontend's packages; on a machine that runs only the
frontend, install `frontend/requirements.txt` instead.

```powershell
python -m pip install -r backend/requirements.txt
```

**Backend** (first terminal). Database setup, `SECRET_KEY` and account passwords are described in
[API.md section 2](API.md#2-setup-and-startup).

```powershell
cd backend
uvicorn app.main:app --reload          # http://127.0.0.1:8000
```

**Frontend** (second terminal, from the repository root):

```powershell
streamlit run frontend/app.py          # http://127.0.0.1:8501
```

Sign in with an account that has been given a password, for example
`python scripts/manage_users.py set-password agent@example.com`. Without a Gemini key the pages
for records work, chat hands the customer to staff, and knowledge-base upload and search report
that they failed.

## 8. Testing

```powershell
cd frontend
pytest                                  # pages and API client against a stand-in backend
cd ../backend
pytest tests/frontend                   # see TESTING.md
```

The frontend tests need no server or database. The contract test checks that every call exists in
the API's OpenAPI schema and that shared constants match. The integration tests drive the pages
against the real FastAPI application, PostgreSQL and LangGraph workflow, with only Gemini
replaced; like other database tests they need `TEST_DATABASE_URL` pointing at a server with
pgvector, and are skipped otherwise.

## 9. Known limitations

- Reloading the tab signs the user out; there is no "remember me" and no token refresh.
- The backend limits sign-ins per client address. The frontend sends the browser's address in
  `X-Forwarded-For`, which the API believes only from addresses in uvicorn's
  `FORWARDED_ALLOW_IPS` (by default this machine; the Docker setup trusts its own network).
  Otherwise **all users share one limit** (10 attempts a minute by default).
- No TLS of its own. Do not expose port 8501 or 8000; use the proxy in [DEPLOYMENT.md](DEPLOYMENT.md).
- Counts and filters worked out in the frontend cover at most the newest 500 records of a kind.
  The two staff ticket pages say so when there are more; the customer pages do not.
- Nothing is pushed to the browser: staff are not notified, and a customer sees a staff decision
  after the next refresh.
- A ticket's "last changed" time does not move when only a message or note is added.
- Customers cannot see the reason written for a refund decision.
- The interface offers no conversation deletion and no customer-initiated ticket escalation,
  although the API has both.
- A refund request for which the backend created no approval case cannot be decided here.
- Upload progress is a spinner, not a percentage.
- No run against the live Gemini API has been made, so real replies have not been seen.
- Checked with Streamlit's test runner and in Microsoft Edge on Windows only.
