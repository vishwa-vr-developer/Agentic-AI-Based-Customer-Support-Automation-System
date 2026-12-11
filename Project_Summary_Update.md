# Project Summary (Update)

**Project:** Agentic AI-Based Customer Support Automation System
**Document date:** 2026-12-09
**Basis:** the source code in this repository, read for this document, plus the verification record in [PROJECT_PROGRESS.md](PROJECT_PROGRESS.md). Test counts and live-run results quoted below come from that record; they were not re-run to write this summary.

---

## Contents

1. [What the system is](#1-what-the-system-is)
2. [Complete architecture, flow diagrams and explanation](#2-complete-architecture-flow-diagrams-and-explanation)
3. [Every tab of every role](#3-every-tab-of-every-role)
4. [Complete tech stack](#4-complete-tech-stack)
5. [Current verification status and known limits](#5-current-verification-status-and-known-limits)

---

## 1. What the system is

A customer-support platform in which customers talk to an AI assistant, and humans stay in control of anything sensitive.

- **Customers** sign in, chat with a multi-agent assistant (orders, payments, refunds, policies), and can see their orders, payments, refunds and tickets.
- **The assistant** is a LangGraph workflow of cooperating agents backed by Google Gemini, PostgreSQL records and a pgvector knowledge base (RAG). It reads records and opens requests. **It never moves money and never decides a refund.**
- **Support agents** work the ticket queue, answer customers, and approve or reject requests the AI is not allowed to decide alone.
- **Administrators** do everything a support agent does, and also manage the knowledge base and see an operations overview.

Three roles exist: `CUSTOMER`, `SUPPORT_AGENT`, `ADMIN`. There is no self-registration; accounts are created by an administrator with `scripts/manage_users.py`.

---

## 2. Complete architecture, flow diagrams and explanation

### 2.1 Layers at a glance

| Layer | Technology | Responsibility |
|---|---|---|
| Presentation | Streamlit (`frontend/`) | Role-based pages. Talks to the backend over HTTP only; it imports no database, LangGraph or Gemini code (a test enforces this). |
| API | FastAPI (`backend/app/api`, `main.py`) | Authentication, role checks, validation, rate limits, one response envelope, 39 operations under `/api/v1` plus health probes. |
| Services and tools | Python (`services/`, `tools/`, `repositories/`) | Business logic, ownership checks, refund and ticket lifecycles, masking, audit rows. |
| Orchestration | LangGraph (`workflows/`, `agents/`) | The multi-agent graph, shared state, human-in-the-loop pause and resume, PostgreSQL checkpoints. |
| AI | Google Gemini via `google-genai` | Classification, sentiment, reply writing, escalation summaries, embeddings. |
| RAG | `backend/app/rag/` | Ingest, chunk, embed, retrieve, ground answers in company documents. |
| Data | PostgreSQL 18 + pgvector | 16 relational tables, a vector table with an HNSW index, and a `langgraph` schema for checkpoints. |
| Delivery | Docker, Compose, Nginx, GitHub Actions | Two images, a production-style stack, HTTPS front door, CI and a manual deploy template. |

### 2.2 Overall system architecture

```mermaid
flowchart TB
    subgraph Users["Users"]
        CUST["Customer"]
        STAFF["Support agent"]
        ADM["Administrator"]
    end

    subgraph Edge["Optional HTTPS front door"]
        NGINX["Nginx: TLS, HSTS, security headers, unknown hosts dropped"]
    end

    subgraph FE["Frontend: Streamlit, port 8501"]
        PAGES["Role-based pages"]
        APICLIENT["httpx API client: token kept in the server-side session"]
    end

    subgraph BE["Backend: FastAPI, port 8000, one worker"]
        MW["Middleware: request id, body limit, CORS, trusted hosts"]
        RL["Rate limits: login, chat, write, upload"]
        AUTH["JWT bearer auth, role read from the database on every request"]
        ROUTES["11 routers: auth, chat, conversations, customers, orders, payments, refunds, tickets, approvals, knowledge base, health"]
        SVC["Services, tools and repositories"]
    end

    subgraph ORCH["LangGraph workflow"]
        GRAPH["Supervisor-led multi-agent graph"]
        CKPT["PostgreSQL checkpointer"]
    end

    subgraph AI["Google Gemini"]
        LLM["Language model"]
        EMB["Embedding model, 768 dimensions"]
    end

    subgraph DB["PostgreSQL 18 with pgvector"]
        REL[("Relational tables")]
        VEC[("document_chunks with HNSW cosine index")]
        LG[("langgraph schema: checkpoints")]
    end

    CUST --> NGINX
    STAFF --> NGINX
    ADM --> NGINX
    NGINX --> PAGES
    PAGES --> APICLIENT
    APICLIENT -->|"HTTP and JSON"| MW
    MW --> RL --> AUTH --> ROUTES --> SVC
    SVC -->|"chat turn, approval resume"| GRAPH
    GRAPH --> CKPT --> LG
    GRAPH -->|"prompts"| LLM
    GRAPH -->|"embed the question"| EMB
    GRAPH -->|"tools, ownership-checked"| SVC
    SVC --> REL
    SVC -->|"ingest documents"| EMB
    SVC -->|"store and search vectors"| VEC
```

**How to read it.** A user's browser only ever reaches the Streamlit server (directly in development, through Nginx in production). Streamlit calls the FastAPI backend with the user's bearer token. FastAPI checks the token, the role and the rate limit, then calls services. For a chat message the service hands the turn to the LangGraph workflow; the agents reach the database only through the same tools and ownership checks the REST endpoints use, so an agent has exactly the rights of the customer in the conversation.

### 2.3 The LangGraph multi-agent workflow

There are 10 agents plus one human-review step: 11 graph nodes.

```mermaid
flowchart TD
    S0(["Customer message"]) --> CLS["Query Classification"]
    CLS --> SEN["Sentiment Analysis"]
    SEN --> SUP{"Supervisor: rule-based routing"}

    SUP -->|"records about the customer"| CUSTA["Customer Agent"]
    SUP -->|"order questions"| ORD["Order Agent"]
    SUP -->|"payment questions"| PAY["Payment Agent"]
    SUP -->|"refund eligibility or request"| REF["Refund Agent"]
    SUP -->|"policy or how-to"| KB["Knowledge Base Agent: RAG"]
    SUP -->|"greeting, unclear, or enough information"| RESP["Response Generation"]
    SUP -->|"risk or failure"| ESC["Human Escalation"]

    CUSTA --> SUP
    ORD --> SUP
    PAY --> SUP
    REF --> SUP
    KB --> SUP

    ESC -->|"approval required"| HR["Human Review: graph pauses"]
    ESC -->|"no approval needed"| RESP
    HR -->|"staff decision resumes the graph"| RESP
    RESP --> E0(["Single reply to the customer"])
```

**Why this shape.**

- **One decision-maker.** Only the Supervisor decides what runs next. Specialists never call each other; they write results into the shared state and return to the Supervisor, which either runs the next planned specialist, answers, or escalates.
- **Rules, not model judgement, for safety.** The Supervisor's routing is deterministic code on top of the classification and sentiment signals. Keyword rules (`agents/rules.py`) can only add caution: more review, more agents. They never approve or execute anything.
- **Bounded.** A supervisor step limit, a LangGraph recursion limit and a loop guard stop runaway graphs; any unknown route goes to a human, never onward.
- **Contained failures.** Every node is wrapped (`workflows/nodes.py`): a crashing agent produces a safe fallback update and a trace entry instead of failing the turn. Escalation failing while approval is required keeps the approval gate closed.
- **One reply per turn.** Only the Response Generation Agent writes customer text. It uses fixed templates wherever a model could only add risk (escalations, review outcomes, clarification, "nothing was looked up").

#### The agents

| # | Agent | What it does | Notes |
|---|---|---|---|
| 1 | **Query Classification** | Labels the message with one of 7 intents (`ORDER_TRACKING`, `PAYMENT_ISSUE`, `REFUND_REQUEST`, `PRODUCT_COMPLAINT`, `TECHNICAL_SUPPORT`, `ACCOUNT_ISSUE`, `GENERAL_QUERY`), a confidence, and extracted identifiers (order number, payment reference, ticket number, …). | Gemini, structured JSON validated by Pydantic. Identifiers are unverified until a tool checks them in the database. |
| 2 | **Sentiment Analysis** | Estimates sentiment, frustration, anger and urgency, and whether escalation is recommended. | An estimate that informs tone and routing; sentiment alone never escalates. |
| 3 | **Supervisor** | Builds a plan of specialists, runs them in order, then evaluates the results: respond or escalate. | Deterministic. See the routing table below. |
| 4 | **Customer Agent** | The customer's own account, order history, ticket history and ticket status. | Read-only; limited to the conversation's customer. |
| 5 | **Order Agent** | Order status, tracking, delivery estimate, order details. | Database tools only; nothing is invented. Understands "it / that order" from earlier in the conversation. |
| 6 | **Payment Agent** | Payment status, failure investigation, pending checks, confirmation, history. | Read-only. It never processes, reverses or retries a payment. |
| 7 | **Refund Agent** | Checks eligibility against configured business rules, answers eligibility questions without recording anything, opens refund *requests*, reports status and history. | The language model decides nothing here. Duplicate requests are prevented, including concurrent ones. |
| 8 | **Knowledge Base Agent** | Runs RAG retrieval and collects passages with their sources. | The grounded answer is written once, later, by the Response agent. |
| 9 | **Human Escalation** | Prepares a case summary for staff and stores it as a ticket plus an escalation (approval) record *before* anything else happens. | Gemini summary with a non-model fallback if the model is unavailable. |
| 10 | **Response Generation** | Writes the one customer-facing reply, with sources and next steps. | Output guard removes false action claims, leaked instructions and credentials. |
| – | **Human Review** (step of the escalation flow) | Uses LangGraph `interrupt` to pause the conversation until staff decide. | Resumes only with a verified, stored staff decision. |

#### Supervisor routing

| Intent | Specialists planned |
|---|---|
| `ORDER_TRACKING` | Order, then Payment if the message mentions a charge or transaction, then Refund if it mentions a refund |
| `PAYMENT_ISSUE` | Payment, then Refund if a refund is mentioned |
| `REFUND_REQUEST` | Refund (Payment first for a payment dispute; Knowledge Base added when policy text is needed) |
| `PRODUCT_COMPLAINT` | Knowledge Base, then Refund if a refund is mentioned |
| `ACCOUNT_ISSUE` / `GENERAL_QUERY` about *the customer's own records* | Customer Agent |
| `TECHNICAL_SUPPORT`, other `GENERAL_QUERY`, ordinary `ACCOUNT_ISSUE` | Knowledge Base |

**Escalation triggers** (any one sends the case to a human):

| Trigger | Priority |
|---|---|
| Possible product safety incident (fire, smoke, shock, injury) | Critical |
| Customer asks for a human, supervisor or manager | Medium, High if frustrated |
| Legal or fraud wording | High |
| Query cannot be classified | Medium |
| Repeated failed attempts, or still unclear after repeated clarification | High / Medium |
| Account action needing identity verification (password, hacked account, change email) | Medium, High for a security incident |
| A refund that needs human approval | High |
| A specialist step failed; high-risk payment; sensitive payment dispute | High |
| Frustrated customer with an unresolved issue; urgent product complaint | High |
| Knowledge base could not answer twice in a row | Medium |
| Supervisor step limit reached | High |

Low-confidence classification gets a clarifying question first; a greeting-only message gets a fixed greeting without calling a model for policy.

### 2.4 One chat turn, end to end

```mermaid
sequenceDiagram
    actor C as Customer
    participant FE as Streamlit
    participant API as FastAPI
    participant SVC as Chat service
    participant G as LangGraph
    participant T as Tools
    participant DB as PostgreSQL
    participant AI as Gemini

    C->>FE: Types a question
    FE->>API: POST /api/v1/chat with bearer token
    API->>API: Request id, body limit, rate limit, token and role check
    API->>SVC: Customer identity taken from the token only
    SVC->>DB: Confirm the conversation belongs to this customer
    SVC->>G: Run the turn on thread = conversation id
    G->>AI: Classify intent and sentiment
    G->>T: Specialist lookups with the customer's own rights
    T->>DB: Read orders, payments, refunds, tickets
    G->>AI: Embed question, retrieve policy passages
    G->>AI: Write the grounded reply
    G->>DB: Checkpoint state, agent traces, messages, audit rows
    G-->>SVC: Reply, sources, next steps, ticket number if any
    SVC-->>API: Reply with a status
    API-->>FE: completed, needs_clarification, escalated, awaiting_approval or failed
    FE-->>C: Message, notices, sources
```

The reply status the browser sees is one of `completed`, `needs_clarification`, `escalated`, `awaiting_approval`, `failed`.

### 2.5 Human-in-the-loop approval (refunds)

```mermaid
sequenceDiagram
    actor C as Customer
    participant G as LangGraph
    participant DB as PostgreSQL
    actor S as Staff member
    participant FE as Human Approvals page
    participant API as FastAPI

    C->>G: "I want a refund for order ..."
    G->>DB: Refund request stored as PENDING_APPROVAL
    G->>DB: Ticket and escalation record stored
    G->>G: interrupt() pauses the graph, state kept in the checkpoint
    G-->>C: "A member of our team needs to approve this" with the ticket number
    S->>FE: Opens the request, reads the customer's words and the review reasons
    S->>FE: Enters a reason, clicks Approve or Reject, confirms
    FE->>API: POST /approvals/{id}/approve or reject
    API->>DB: Verify staff role, store the decision, update refund status
    API->>G: Resume the paused thread with the stored decision
    G-->>C: The decision appears in the chat and in My Refunds
```

Key guarantees: the decision is verified and stored **before** the graph resumes; the pause survives a server restart because the state is checkpointed in PostgreSQL; a second approver racing the first cannot get a success reply; requests older than the expiry (default 168 hours) can only be rejected. **Approved means authorised, not paid** — no payment provider is integrated, so a refund stops at `APPROVED` and the customer's "Money returned" column stays "No".

Refund lifecycle (enforced in `core/business_rules.py`):

`REQUESTED → PENDING_APPROVAL → APPROVED → PROCESSING → COMPLETED` (or `REJECTED` / `FAILED`; `FAILED` can retry `PROCESSING`). Only a payment-provider confirmation may set `COMPLETED`.

Ticket lifecycle: `OPEN`, `IN_PROGRESS`, `WAITING_FOR_CUSTOMER`, `ESCALATED`, `RESOLVED`, `CLOSED` with an allowed-transition table; the backend refuses illegal moves and the UI shows its reason.

### 2.6 RAG: knowledge-base pipeline

```mermaid
flowchart LR
    subgraph Ingest["Ingestion (admin upload or scripts/ingest_documents.py)"]
        UP["Upload: pdf, docx, txt, md, csv, up to 10 MB"] --> VAL["Validate type, size, emptiness"]
        VAL --> LOAD["Extract text: pypdf, python-docx, plain text"]
        LOAD --> CLEAN["Clean text"]
        CLEAN --> CHUNK["Chunk: 1000 characters, 200 overlap, heading repeated, duplicates dropped"]
        CHUNK --> EMBED["Gemini embeddings, 768 dimensions"]
        EMBED --> STORE[("document_chunks: pgvector, HNSW cosine index")]
        VAL --> META[("knowledge_documents: version, status, visibility")]
    end

    subgraph Query["Answering (inside a chat turn)"]
        Q["Customer question"] --> PRE["Preprocess query"]
        PRE --> QE["Embed the question"]
        QE --> SEARCH["Cosine search: top 5, similarity at least 0.70, PUBLIC documents only"]
        STORE --> SEARCH
        SEARCH --> RER["Optional LLM rerank, off by default"]
        RER --> CTX["Build context: at most 5 passages, 12,000 characters"]
        CTX --> GEN["Grounded generation with source labels"]
        GEN --> CHECK["Source checks and evidence level"]
        CHECK --> ANS["Reply with 'Based on' sources"]
    end
```

- **Visibility.** Each document is `PUBLIC` (may answer customers) or `INTERNAL` (never reaches customers; staff can search it from the Search tab).
- **Versioning.** Re-uploading replaces the current version; older versions are kept and can be listed. Exact duplicates are detected. A failed replacement does not leave two "current" versions. Status runs `PENDING → PROCESSING → COMPLETED` or `FAILED`.
- **No evidence, no policy answer.** With no retrieved passage, no model is asked about company policy; the customer gets a "couldn't find it" style reply, and two such answers in a row escalate.
- **Configuration.** Everything above is tunable with `RAG_*` environment variables. The 0.70 threshold and chunk sizes are development defaults and have not been calibrated on real data.

### 2.7 Data model

16 relational tables plus the LangGraph checkpoint schema.

```mermaid
erDiagram
    users ||--o| customers : "has profile"
    customers ||--o{ orders : places
    customers ||--o{ conversations : has
    customers ||--o{ support_tickets : opens
    customers ||--o{ refunds : requests
    customers ||--o{ escalation_requests : raises
    orders ||--o{ order_items : contains
    products ||--o{ order_items : "sold as"
    orders ||--o{ payments : "paid by"
    orders ||--o{ refunds : "refunded by"
    payments ||--o{ refunds : "refunded from"
    conversations ||--o{ messages : holds
    conversations ||--o{ agent_execution_logs : traces
    support_tickets ||--o{ ticket_events : "history"
    support_tickets ||--o{ escalation_requests : "escalated as"
    escalation_requests ||--o{ refunds : "approves"
    users ||--o{ knowledge_documents : uploads
    knowledge_documents ||--o{ document_chunks : "split into"
```

| Table | Purpose |
|---|---|
| `users` | Sign-in accounts: email, Argon2id password hash, role, active and verified flags |
| `customers` | Customer profile (name, phone, address, city) linked one-to-one to a user |
| `products`, `orders`, `order_items` | Catalogue and order history with delivery and cancellation dates |
| `payments` | Payment attempts and outcomes; only masked data is ever shown, no card data is stored |
| `refunds` | Refund requests with reason, amount, status, decision notes, who decided |
| `support_tickets`, `ticket_events` | Cases and their full timeline (messages, internal notes, status changes, assignment, decisions) |
| `escalation_requests` | The approval record: context, conversation to resume, who decided, when and why |
| `conversations`, `messages` | Chat history; sender is `CUSTOMER`, `AI`, `HUMAN_AGENT` or `SYSTEM`; archiving instead of deleting |
| `agent_execution_logs` | Per-agent execution trace for each turn |
| `audit_logs` | Who did what, linked to the same request id as logs and traces |
| `knowledge_documents`, `document_chunks` | Documents with version, status and visibility; their embedded passages |
| `langgraph.*` (checkpoint tables) | Conversation memory and paused workflows, in a separate schema |

Schema changes are managed by 5 Alembic migrations; upgrade and downgrade were tested.

### 2.8 Security and reliability architecture

| Concern | How it is handled |
|---|---|
| Authentication | Argon2id passwords; JWT with mandatory expiry (30 minutes default) and issuer; no default signing key (the API refuses to start without one of at least 32 characters). |
| Authorization | Role and active state are re-read from the database on every request. Identity comes from the token only. Another customer's record answers `404`, not `403`. Staff-only fields are filtered from customer responses. |
| Agent safety | Agents act with the customer's rights; ownership of every looked-up record is re-checked; model output passes an output guard (no "I have refunded you" claims, no leaked system instructions or internal names, no credentials). |
| Data protection | Payment data masked; card-like numbers kept out of conversation titles; logs are JSON, redacted, and never contain request bodies. |
| Abuse control | Per-endpoint rate limits (login 10, chat 20, writes 30, uploads 10 per minute), request body limit, chat timeout, a separate thread pool for chat (`CHAT_MAX_CONCURRENCY`, default 40). |
| Idempotency | Refund requests carry an `Idempotency-Key`, so a retried request is never recorded twice. |
| Observability | One request id links the request log, agent traces and audit rows. |
| Production checks | Start-up refuses unsafe settings when `APP_ENV=production` (wildcard CORS, debug on, and similar); secrets are read from files; Swagger UI is off in production unless enabled. |
| Container hardening | Non-root user (uid 10001), `no-new-privileges`, all capabilities dropped, database on an internal network with no published port, logs rotated. |

### 2.9 Deployment architecture

```mermaid
flowchart LR
    Internet(("Internet")) -->|"80 and 443"| PROXY["proxy: nginx-unprivileged (profile: https)"]
    PROXY --> FRONT["frontend: Streamlit image, 8501"]
    FRONT -->|"BACKEND_API_URL"| BACK["backend: FastAPI image, 8000"]
    BACK --> DBC[("db: pgvector/pgvector 0.8.7 on PostgreSQL 18")]
    MIG["migrate: one-off tools profile"] --> DBC
    BACK --> UPL[("uploads volume")]
    DBC --> PGD[("pgdata volume")]
    BACK -->|"HTTPS API calls"| GEM["Google Gemini API"]

    subgraph Net1["Docker network: app"]
        PROXY
        FRONT
        BACK
    end
    subgraph Net2["Docker network: data, internal only"]
        DBC
        MIG
    end
```

- **Two images from one `Dockerfile`**: `backend` and `frontend`, both built from `python:3.13-slim-trixie` with pinned dependencies (`backend/constraints.txt`).
- **Docker Compose** (`docker-compose.yml`): `db`, `backend`, `frontend`, an optional `proxy` (profile `https`) and a one-off `migrate` job (profile `tools`) that is deliberately never part of `up`.
- **Secrets** are Docker secrets read from files (`DB_PASSWORD_FILE`, `SECRET_KEY_FILE`, `GEMINI_API_KEY_FILE`), generated by `scripts/init_secrets.py`.
- **Single backend worker by design**: rate limits and conversation locks live in process memory.
- **CI** (`.github/workflows/ci.yml`): lint and file checks; tests on Python 3.13 (pinned) and 3.11 (oldest supported) against a throwaway pgvector database; Bandit and pip-audit; Docker job that builds both images, brings the stack up, runs a smoke test, checks the HTTPS proxy, runs backup, verify and restore, and scans logs for leaked secrets.
- **Deploy** (`deploy.yml`): a manual, SSH-based template that backs up the database, migrates, starts the stack and smoke-tests it.
- **Operations scripts**: `db_backup.py` (backup, verify, restore), `migrate.py` (upgrade only), `smoke_test.py`, `log_report.py`.

---

## 3. Every tab of every role

### 3.1 How navigation works

- The sign-in page is the only page without a role. After sign-in the sidebar shows the user's name, a role badge, the role's pages, and a **Sign out** button.
- Each page has a **Refresh** button (clears cached data) and shows success, info, warning and error messages in a reserved area at the top.
- Pages are role-gated in the browser **and** every request is role-checked again by the backend.
- The login token lives only in the Streamlit server session, so reloading the browser tab signs the user out.

| Page | Customer | Support agent | Administrator |
|---|:---:|:---:|:---:|
| Sign in | ✔ | ✔ | ✔ |
| Dashboard | ✔ | | |
| AI Support Chat | ✔ | | |
| My Orders | ✔ | | |
| My Payments | ✔ | | |
| My Refunds | ✔ | | |
| My Support Tickets | ✔ | | |
| Admin Dashboard | | | ✔ (lands here) |
| Support Dashboard | | ✔ (lands here) | ✔ |
| Ticket Management | | ✔ | ✔ |
| Human Approvals | | ✔ | ✔ |
| Knowledge Base | | ✔ (view and search) | ✔ (plus upload and delete) |
| Settings | ✔ | ✔ | ✔ |

---

### 3.2 Sign in (all roles)

- **Fields:** Email and Password, **Sign in** button.
- **Behaviour:** both fields are required; a wrong email or password shows "Incorrect email or password."; an expired session returns here with a notice; the password field is cleared after every click.
- **No registration.** The page states "Accounts are created by your administrator."

---

### 3.3 CUSTOMER role (7 pages)

#### 3.3.1 Dashboard
A one-screen overview of the customer's account.

- **Four metric cards:** Total orders; Pending orders (not yet delivered, cancelled or returned); Open support tickets (not resolved or closed); Pending refunds (waiting for a decision).
- **Recent orders:** the latest 5 with Order ID, Date, Status, Total.
- **Recent conversations:** the latest 5, each with date, status badge and an **Open** button that jumps to that conversation in AI Support Chat.
- **Your profile:** Name, Email, Phone, City, Customer since.

#### 3.3.2 AI Support Chat
The main feature: a conversation with the LangGraph assistant.

- **Conversation picker** (all previous chats, newest first) and a **New chat** button.
- **Message history** in a scrollable box: the customer's messages, the assistant's replies, and a "Support agent" label on messages written by staff. Shows the latest 100 messages with a note if there are more.
- **Message box** (up to 4,000 characters). While the assistant works, the message and a "working on your question" indicator appear and the input is disabled.
- **What the assistant can do:** answer policy and how-to questions from the knowledge base (with "Based on: …" sources); look up order status, tracking and delivery; payment status; the customer's tickets and account status; check refund eligibility; open a refund request; escalate.
- **Notices under the chat:**
  - *Awaiting approval* — "A member of our team needs to approve this request", with the ticket number.
  - *Escalated* — "This conversation was passed to our support team", with the ticket number.
  - *Ticket created* — shows the ticket number.
  - *Failed* — "The assistant could not complete this request."
  - **Next steps** — a bulleted list when the reply suggests some.
- **Safe handling of failures:** the conversation is created before the message is sent, so history is not lost if a reply is; an unsent message is kept so it can be copied and resent; if the outcome is unknown the user is warned to check the conversation before sending again.
- **Titles:** a conversation is titled from the first message (shortened), unless the text looks like a card number.

#### 3.3.3 My Orders
- **Orders table** (10 per page, with pager): Order ID, Date, Status (colour badge), Total, Payment (latest payment outcome, or "No payment record").
- **Order details** (choose an order): status badge; an items table (Item, Quantity, Unit price); Total, Ordered, Delivery state, Tracking number, Estimated delivery, Delivered, Shipping address; and a **Payments** table for that order (Payment ID, Method, Amount, Status).

#### 3.3.4 My Payments
- **Payments table** (20 per page): Payment ID, Order, Date, Amount, Method (masked), Status.
- A hint reminds the customer they can ask in chat or open a ticket if something is wrong. Read-only: a customer cannot change a payment here.

#### 3.3.5 My Refunds
Two sub-tabs:

1. **My requests** — table with Refund number, Order, Requested date, Amount, Reason, Status, Decided (date or "Not yet"), **Money returned** (Yes/No). A note explains that *Approved means authorised; it is paid only when "Money returned" says Yes.*
2. **Request a refund** — form: **Order** (required), **Reason** (defective, damaged, wrong item, not as described, not delivered, order cancelled, charged twice, changed my mind, other), **What happened?** (optional), **Amount** (optional; empty means the full refundable amount). The backend decides eligibility after submit and the result is shown as a message with the refund number, status and any ticket number; a refusal explains the reasons. Each submission uses an idempotency key, so a retry after a timeout cannot create a second request.

#### 3.3.6 My Support Tickets
Two sub-tabs:

1. **My tickets** — table (Ticket, Subject, Category, Priority, Status, Opened; 20 per page). Choose a ticket to see: subject, status and priority badges, ticket number, category, opened and resolved dates; a notice if it was escalated; the **history timeline** (only customer-visible entries — internal staff notes never reach the customer); and a **Your message** reply form. A closed ticket cannot be replied to (the page says to open a new one); a resolved ticket still accepts a reply.
2. **New ticket** — Subject, Category (Order, Payment, Refund, Product, Account, Other), Description. Priority is set by the system from the category (for example payment and account default to High).

#### 3.3.7 Settings
See [3.6](#36-settings-all-three-roles).

---

### 3.4 SUPPORT_AGENT role (5 pages)

#### 3.4.1 Support Dashboard (landing page)
A workload snapshot.

- **Seven metric cards:** Assigned to me; Assigned tickets (to anyone); Open tickets; Escalated; High priority; Urgent; Pending approvals.
- **Recently changed tickets:** the 10 most recently updated, with Ticket, Subject, Priority, Status, Last changed.
- A button **Open ticket management** jumps to that page.
- Figures cover the newest 500 tickets; a caption says so when there are more.

#### 3.4.2 Ticket Management
The working queue.

- **Filters:** free-text Search (number, subject, description, category), Status, Priority, and a checkbox **Only tickets assigned to me**.
- **Table** (25 per page): Ticket, Subject, Priority, Status, Assigned ("You", "Agent …" or "Unassigned"), Customer name, Created, Last changed.
- **Open a ticket** to see: the subject, status and priority badges, description, ticket number, category, assignee, created and last-changed times, resolution notes; and a **Customer** card (Name, Email, Phone, City, Account active/inactive).
- **Five sub-tabs on an open ticket:**
  1. **History** — the full timeline including internal notes (marked "Internal note"), status and priority changes, assignment, escalation and decisions.
  2. **Update** — change **Status** and **Priority**; **Assignment** (leave as is, assign to me, or assign to the least busy agent); optional internal **Note**. The backend enforces the allowed status transitions and shows the reason if a move is refused.
  3. **Reply to customer** — a message the customer will see on their ticket.
  4. **Internal note** — visible to staff only, never to the customer.
  5. **Escalate** — a required reason and a priority (default High).

#### 3.4.3 Human Approvals
Requests the AI is not allowed to decide alone (currently refund requests that need a person).

Two sub-tabs:

1. **Pending** — oldest first, with Ticket, Priority, Reason, Requested, Expires. Choose one to review:
   - **Case card:** approval ID, ticket, originating conversation, reason for escalation, requested and expiry times, status and priority.
   - **Customer card:** name, email, whether the account is active.
   - **Refunds awaiting this decision:** refund number, order, requested amount, reason, status; **the customer's own words**; and a **"Why a person must decide"** list of the review reasons.
   - **Case details** expander: the full stored context.
   - **Decision reason** (required text), then **Approve** or **Reject**. A confirmation warning ("You are about to approve ticket … (amount). This cannot be undone.") must be accepted with **Yes** (or **Cancel**).
   - A decision is shown only after the API confirms it; on success the customer's paused conversation resumes and receives the decision. A conflict (someone else decided first, or the request expired) is reported as "Not recorded".
2. **Decided** — your decisions in this session (ticket, result, time, whether the conversation resumed, the reply sent to the customer) and the most recent decided refunds (latest 100 requests) with the reason given.

#### 3.4.4 Knowledge Base (read and search)
The documents behind the assistant's answers.

- **Documents tab:** filter by name; checkbox **Include replaced versions**; table with Name, Type, Status, Visibility, Category, Version, Passages (number of chunks), Uploaded. Choose a document for details (ID, file, category, version, whether current, passages, upload time, and the error text if ingestion failed).
- **Search tab:** test what the assistant would retrieve. Enter a query, an optional category, and optionally **Also search internal documents**; each hit shows its source, a similarity score and the passage. Useful for checking whether a policy is findable.
- Support agents **cannot** upload or delete.

#### 3.4.5 Settings
See [3.6](#36-settings-all-three-roles).

---

### 3.5 ADMIN role (6 pages)

An administrator has the four staff pages above, identical in every way, with these additions, plus one page of their own.

#### 3.5.1 Admin Dashboard (landing page)
Operational overview.

- **Six metric cards:** Support tickets (all statuses); Open tickets; Resolved tickets (resolved or closed); Pending refunds; Pending approvals; Knowledge documents (current versions).
- **System status:** coloured badges from the backend readiness check — database, vector store, schema, and whether the AI service is configured.
- **Newest tickets:** the latest 10.
- **Not available yet:** an explicit note that *total customers* and *recent agent activity* are not shown, because the backend has no endpoint for them.

#### 3.5.2 Support Dashboard, Ticket Management, Human Approvals
Same as for a support agent (3.4.1 to 3.4.3). Administrators can also decide approvals.

#### 3.5.3 Knowledge Base (full control)
Everything in 3.4.4, plus:

- **Upload tab (admin only):** choose a file (PDF, DOCX, TXT, MD or CSV, up to 10 MB), optional document name and category, and **Visibility** — `Internal` (default; only for staff) or `Public` (used to answer customers). The file is validated in the browser, then again by the backend, then processed before the reply: the result reports the number of passages and whether the file was a duplicate.
- **Delete document (admin only):** on a selected document, with a confirmation ("Delete … and all its passages? This cannot be undone.").

#### 3.5.4 Settings
See below.

---

### 3.6 Settings (all three roles)

- **Account card:** Name, Email, Role.
- **Change password:** current password, new password (at least 10 characters), repeat; the fields are cleared after submit; a wrong current password is reported.
- **Service:** shows whether the support service is available or partly unavailable.
- **Sign out** button.

---

### 3.7 What each role can do through the API

(The browser exposes only the pages above; the API is the real authority.)

| Capability | Customer | Support agent | Admin |
|---|:---:|:---:|:---:|
| Sign in, view own account, change own password | ✔ | ✔ | ✔ |
| Chat with the assistant; create conversations | ✔ | | |
| Read own profile, orders, payments, tickets | ✔ | | |
| Look up any customer, any ticket | | ✔ | ✔ |
| Open a ticket | for self | for a named customer | for a named customer |
| Request a refund | ✔ | | |
| List refunds | own | all | all |
| Approve or reject refunds and approvals | | ✔ | ✔ |
| Update, assign, add notes to tickets | | ✔ | ✔ |
| Add a message to a ticket; escalate a ticket | own | any | any |
| Search the knowledge base (including internal) | | ✔ | ✔ |
| List knowledge documents | | ✔ | ✔ |
| Upload or delete knowledge documents | | | ✔ |
| Create accounts and set passwords | via `scripts/manage_users.py` on the server | | |

---

## 4. Complete tech stack

### 4.1 Languages and runtime
| Item | Detail |
|---|---|
| Python | 3.11 or newer required; developed and verified on 3.13 (images use `python:3.13-slim-trixie`) |
| SQL | PostgreSQL dialect, via SQLAlchemy and Alembic |
| Shell, PowerShell, Dockerfile, YAML | Scripts, `install_pgvector_windows.ps1`, Docker and Compose, GitHub Actions workflows |
| HTML/CSS | Streamlit theming and one custom stylesheet (`frontend/styles/main.css`) |
| Mermaid | Architecture diagrams in `docs/diagrams/` (validated with the official Mermaid v11 parser) |

### 4.2 Backend and API
| Package | Purpose |
|---|---|
| **FastAPI** (0.165) | REST framework, OpenAPI and Swagger UI |
| **Uvicorn** (standard) | ASGI server |
| **python-multipart** | Sign-in form and file-upload parsing |
| **Pydantic** v2 and **pydantic-settings** | Request and response validation, typed configuration from environment and `.env` |
| **python-dotenv** | Loading `.env` |
| **argon2-cffi** | Argon2id password hashing |
| **PyJWT** | JSON Web Tokens |

### 4.3 AI, agents and RAG
| Package or service | Purpose |
|---|---|
| **LangGraph** (1.2) | Multi-agent state graph, conditional edges, `interrupt` and resume |
| **langgraph-checkpoint-postgres** | Durable conversation checkpoints in PostgreSQL |
| **LangChain** (1.5) and **langchain-core** | Installed; `langchain-core` interfaces back the Gemini adapters in `services/langchain_gemini.py`, which only tests use at present. The live chat and RAG paths call `google-genai` directly |
| **langchain-google-genai** | Used by those adapters |
| **google-genai** (3.7) | Direct Gemini SDK used by the LLM and embedding services |
| **langchain-text-splitters** | `RecursiveCharacterTextSplitter` for chunking |
| **pypdf** | PDF text extraction |
| **python-docx** | Word document extraction |
| **Google Gemini API** | Language model `gemini-3.5-flash-lite` and embedding model `gemini-embedding-001` (768 dimensions), both set in configuration, not in code |

### 4.4 Database
| Item | Purpose |
|---|---|
| **PostgreSQL 18** | Primary database (verified on 18.6) |
| **pgvector 0.8.7** | Vector type and similarity search; HNSW index (m = 16, ef_construction = 64) with cosine operators |
| **pgvector** (Python, 0.5) | SQLAlchemy vector column type |
| **SQLAlchemy 2** | ORM and query layer |
| **Alembic** | Schema migrations (5 versions) |
| **psycopg 3** (binary, pool) | PostgreSQL driver and connection pooling (also used for LangGraph checkpoints) |
| **Visual Studio 2022 C++ Build Tools** | Used once on the development machine (Windows) to build pgvector |

### 4.5 Frontend
| Package | Purpose |
|---|---|
| **Streamlit** (1.68 or newer) | Web UI, multipage navigation, chat widgets, forms |
| **httpx** | HTTP client for all backend calls |
| **pandas** | Tables in the UI |
| **Jinja2** | Streamlit dependency listed explicitly |
| **Material icons** | Page and button icons (Streamlit's built-in set) |

### 4.5a Document formats handled
PDF, DOCX, TXT, Markdown (`.md`) and CSV for knowledge-base ingestion.

### 4.6 Testing, quality and security tooling
| Tool | Purpose |
|---|---|
| **pytest**, **pytest-mock**, **pytest-asyncio** | Test framework, mocking, async tests |
| **pytest-cov** and **coverage** | Coverage (95% statements and branches recorded for the backend) |
| **ruff** | Linting (`ruff.toml`) |
| **Bandit** | Static security scan of the code |
| **pip-audit** | Known-vulnerability scan of dependencies |
| **psutil** and `scripts/load_test.py` | Load testing and resource measurement |
| **Playwright** | Browser checks, used from a temporary folder, not a project dependency |
| `scripts/check.py` | One entry point: unit, integration, api, agents, rag, security, performance, evaluation, frontend, lint, audit, coverage, live, load |

Tests are organised under `backend/tests/{unit, integration, api, agents, rag, security, performance, frontend, evaluation, fixtures}` and `frontend/tests`. Fifteen "live" tests call the real Gemini API and are excluded unless run with `check.py live`.

### 4.7 Containers, delivery and operations
| Tool | Purpose |
|---|---|
| **Docker** (multi-stage `Dockerfile`) | Backend and frontend images, non-root, health checks |
| **Docker Compose** | `db`, `backend`, `frontend`, `proxy`, `migrate`; internal data network; Docker secrets |
| `pgvector/pgvector:0.8.7-pg18-trixie` | Database image |
| **Nginx** (`nginx-unprivileged:1.30-alpine`) | TLS termination, HTTP-to-HTTPS redirect, HSTS and security headers, ACME challenge path, certificate renewal hook |
| **GitHub Actions** | CI (`ci.yml`) and manual SSH deploy template (`deploy.yml`) |
| **actionlint**, **hadolint** | Workflow and Dockerfile linting in CI |
| **OpenSSL** | Throwaway certificate for the CI HTTPS test |
| **pg_dump / restore tooling** via `scripts/db_backup.py` | Backup, verification and restore |
| `backend/constraints.txt` | Exact pinned versions used by images and CI |

### 4.8 Project scripts (`scripts/`)
`setup_database.py`, `seed_database.py`, `setup_checkpointer.py`, `ingest_documents.py`, `evaluate_rag.py`, `manage_users.py`, `migrate.py`, `init_secrets.py`, `db_backup.py`, `smoke_test.py`, `log_report.py`, `load_test.py`, `check.py`, `install_pgvector_windows.ps1`.

### 4.9 Documentation set
`README.md`, `PROJECT_PROGRESS.md`, and in `docs/`: SYSTEM_ARCHITECTURE, AGENT_ARCHITECTURE, LANGGRAPH_ARCHITECTURE, RAG_ARCHITECTURE, RAG_IMPLEMENTATION, DATABASE_ARCHITECTURE, GEMINI_INTEGRATION, AGENT_TOOLS, API, FRONTEND, TESTING, SECURITY_GUIDE, ENVIRONMENT_SETUP, DOCKER_GUIDE, DEPLOYMENT, CI_CD_GUIDE, DATABASE_BACKUP_RESTORE, PROJECT_ARCHITECTURE; four diagrams in `docs/diagrams/`; and in `reports/`: test, agent evaluation, RAG evaluation, performance, security audit and final verification reports.

---

## 5. Current verification status and known limits

*Source: [PROJECT_PROGRESS.md](PROJECT_PROGRESS.md), last updated 2026-12-09. Not re-run for this summary.*

**Built:** all ten planned phases are implemented.

**Verified against the real Gemini API (development machine, 2026-12-08 and 2026-12-09, one attempt each, not accuracy measurements):** policy answers with sources; order, payment and ticket lookups matching the database; a refund request pausing for approval, being approved by an admin and resuming; human-escalation tickets; 22 manual browser scenarios across a customer, a support agent and an admin, including prompt-injection and cross-customer probes; knowledge-base upload and retrieval of a new document.

**Automated tests recorded:** backend 666 passed (15 live deselected), frontend 83 passed, ruff clean; backend coverage 95%; Bandit with no high findings and pip-audit with no known vulnerabilities (Phase 9 and 10 records).

**Not yet done or not verified**

| Area | Status |
|---|---|
| Live test suite (15 tests) and the RAG answer-quality evaluation | Not run |
| Docker images, Compose stack, Nginx HTTPS and both GitHub workflows | Written, schema-checked only; Docker is not installed on the development machine and the project is not a git repository yet |
| Deployment | Nothing deployed; needs a GitHub repository, server, domain, certificate, backup schedule |
| Payment provider | None exists, so approved refunds stay `APPROVED` and never reach `COMPLETED` |
| Notifications | None: staff are not notified of escalations and customers are not notified of decisions; they must open the app |
| Escalation wording | Escalation keywords are English only; on a held-out set, escalation recall was 55.6%, and unfamiliar phrasings can be missed |
| Retrieval tuning | The 0.70 similarity threshold and chunk sizes are untuned; HNSW search is approximate |
| Business rules | Refund windows (10 days, 30 for faults), limits and priorities are development defaults, not company policy |
| Scale | One backend worker; rate limits and conversation locks are per-process; no token revocation or refresh tokens; no checkpoint retention policy |
| Frontend limits | Reloading the tab signs the user out; tables and counts cover at most 500 records; Edge was the only browser tested; no accessibility testing |
| Missing admin features | No UI for creating users, no total-customer count, no recent-agent-activity view, no staff directory for assigning a chosen agent |
| Open owner actions | Replace the Gemini key that was shared in a chat; change the weak PostgreSQL superuser password; set `BACKEND_HOST` to `127.0.0.1` for local work |
