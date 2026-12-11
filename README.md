# Agentic AI-Based Customer Support Automation System

**Live demo:** <https://13.203.76.254.sslip.io> (AWS EC2, fictional data, sign-in required;
expected to stay online until March 2027 at the latest)

> **Project status (2026-12-11):** deployed with Docker Compose on one AWS EC2 server behind
> Nginx with a Let's Encrypt certificate; CI passes on GitHub Actions. This is a demonstration,
> **not production-proven**: no payment provider, no notifications, one backend instance, and
> English-only escalation keywords. Pre-deployment testing:
> [final verification](reports/final_verification.md).

## Screenshots

**Customer asks for a refund: the assistant records the request and waits for a person**

![AI support chat with a refund request submitted for review](docs/screenshots/chat-refund-request.png)

**A staff member reviews the case and decides**

![Human approval screen with the refund details and confirmation](docs/screenshots/staff-approval.png)

**The decision is recorded and the paused conversation resumes**

![Confirmation that the ticket was approved](docs/screenshots/approval-recorded.png)

**Customer dashboard**

![Customer dashboard with orders, tickets and profile](docs/screenshots/customer-dashboard.png)

## Project Overview

An industry-style customer support platform in which a team of specialized AI agents,
orchestrated by LangGraph and powered by Google Gemini, handles customer enquiries about
orders, payments, refunds and company policies. Company knowledge is retrieved through RAG
backed by PostgreSQL with pgvector, and sensitive cases are escalated to human staff.

## Problem Statement

Support teams spend most of their time on repetitive questions (order status, payment
problems, refund rules, policy lookups). Customers wait, agents burn out, and answers are
inconsistent. Simple chatbots cannot look up real customer data or follow policy, and fully
autonomous bots are risky for money-related actions.

## Project Objectives

- Resolve routine support queries automatically and accurately using real customer data.
- Ground policy answers in company documents and cite sources.
- Route each query only to the agents it needs, keeping latency and cost low.
- Keep humans in control of risky actions (e.g. large refunds) through an approval workflow.
- Provide full auditability of every agent decision.

## Main Features

- Customer chat with order, payment and refund assistance
- LangGraph workflow: classification, sentiment, supervisor routing, customer, order, payment,
  refund, knowledge base, response generation and human escalation agents
- RAG over PDF, DOCX, TXT, Markdown and CSV documents, with source references
- Human approval that pauses and resumes the conversation
- JWT sign-in with customer, support-agent and administrator roles
- Staff pages for tickets, approvals and the knowledge base
- Audit log and agent execution trace
- Docker Compose deployment with TLS proxy, migrations, backup and restore, CI workflow

## Technology Stack

| Area | Technology |
|---|---|
| Language | Python 3.11+ (verified on 3.13) |
| Multi-agent orchestration | LangGraph |
| LLM / embeddings | Google Gemini |
| Database | PostgreSQL |
| Vector storage | PostgreSQL + pgvector |
| Backend | FastAPI (+ Uvicorn) |
| Frontend | Streamlit |
| RAG framework | LangChain |
| ORM / migrations | SQLAlchemy, Alembic |
| Testing | Pytest |
| Deployment | Docker, Docker Compose |

## Architecture

```
Browser -> Nginx (TLS) -> Streamlit -> FastAPI (auth, limits) -> LangGraph agents -> Google Gemini
                                                                       |
                                                     PostgreSQL + pgvector (records,
                                                     embeddings, history, checkpoints)
```

Diagrams and data flow: [docs/PROJECT_ARCHITECTURE.md](docs/PROJECT_ARCHITECTURE.md).

Deployment and operation:

- [Deployment: server, HTTPS, migrations, monitoring](docs/DEPLOYMENT.md)
- [Docker guide](docs/DOCKER_GUIDE.md)
- [Environment and secrets](docs/ENVIRONMENT_SETUP.md)
- [Database backup and restore](docs/DATABASE_BACKUP_RESTORE.md)
- [CI/CD](docs/CI_CD_GUIDE.md)
- [Security guide](docs/SECURITY_GUIDE.md)

Detailed documents:

- [FastAPI backend: setup, endpoints, authorization, examples](docs/API.md)
- [Streamlit frontend: pages, sign-in, configuration, startup](docs/FRONTEND.md)
- [System architecture](docs/SYSTEM_ARCHITECTURE.md)
- [Agent architecture](docs/AGENT_ARCHITECTURE.md)
- [LangGraph workflow implementation](docs/LANGGRAPH_ARCHITECTURE.md)
- [RAG architecture](docs/RAG_ARCHITECTURE.md)
- [RAG implementation](docs/RAG_IMPLEMENTATION.md)
- [Agent tools and business logic](docs/AGENT_TOOLS.md)
- [Database architecture](docs/DATABASE_ARCHITECTURE.md)
- [Gemini integration](docs/GEMINI_INTEGRATION.md)
- [Testing and quality checks](docs/TESTING.md)
- Evaluation reports: [tests](reports/test_report.md), [agents](reports/agent_evaluation.md),
  [RAG](reports/rag_evaluation.md), [security](reports/security_audit.md),
  [performance](reports/performance_report.md), [final verification](reports/final_verification.md)
- Mermaid diagrams: [system](docs/diagrams/01_system_architecture.md),
  [LangGraph workflow](docs/diagrams/02_langgraph_workflow.md),
  [RAG pipeline](docs/diagrams/03_rag_pipeline.md),
  [database ERD](docs/diagrams/04_database_erd.md)

## Folder Structure

```
.
├── backend/
│   ├── app/
│   │   ├── agents/        # LangGraph agent nodes
│   │   ├── api/           # FastAPI routers, dependencies, error format
│   │   ├── middleware/    # request logging, body limit, rate limiter
│   │   ├── core/          # settings, security, logging
│   │   ├── database/      # engine / session
│   │   ├── models/        # SQLAlchemy models
│   │   ├── repositories/  # data access
│   │   ├── schemas/       # Pydantic schemas
│   │   ├── services/      # business use-cases
│   │   ├── rag/           # ingestion and retrieval
│   │   ├── workflows/     # LangGraph graph and state
│   │   ├── tools/         # agent tools
│   │   └── main.py        # FastAPI entry point
│   ├── alembic/           # database migrations
│   ├── tests/
│   └── requirements.txt
├── frontend/              # Streamlit app: app.py, views/, components/, api/, tests/
├── knowledge_base/        # uploaded company documents (contents git-ignored)
├── scripts/               # utility scripts
├── docker/                # database init, Nginx configuration
├── docs/                  # architecture docs and Mermaid diagrams
├── reports/               # test, evaluation, security and performance results
├── .github/workflows/     # CI and deployment template
├── Dockerfile, docker-compose.yml, .dockerignore
├── .env.example, .env.production.example
├── .gitignore
├── README.md
└── PROJECT_PROGRESS.md
```

## Start with Docker

Needs a recent Docker with Compose v2, Python, and a Gemini API key ([guide](docs/DOCKER_GUIDE.md)):

```bash
python3 scripts/init_secrets.py                    # Windows: python
cp .env.production.example .env.production         # Windows: Copy-Item
# paste your Gemini key into secrets/gemini_api_key
docker compose --env-file .env.production build
docker compose --env-file .env.production up -d --wait db
docker compose --env-file .env.production run --rm migrate
docker compose --env-file .env.production up -d --wait
docker compose --env-file .env.production exec backend \
  python /app/scripts/manage_users.py create you@your-domain --name "Your Name" --role ADMIN
```

Then open http://127.0.0.1:8501.

## Prerequisites (local development)

- Python 3.11 or newer
- A Google Gemini API key (https://aistudio.google.com/)
- PostgreSQL 15+ with the **pgvector** extension

## Initial Setup

```powershell
# 1. Create and activate a virtual environment (from the repository root)
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # Windows PowerShell
# source .venv/bin/activate           # macOS / Linux

# 2. Install dependencies
python -m pip install -r backend/requirements.txt

# 3. Create your environment file
Copy-Item .env.example .env           # cp .env.example .env on macOS / Linux
# then edit .env and fill in the values
```

### Database (Phase 2)

Install pgvector first ([instructions](docs/DATABASE_ARCHITECTURE.md#pgvector-setup)), then with the
virtual environment active:

```powershell
python scripts/setup_database.py      # role, databases, extension; writes .env URLs
cd backend; alembic upgrade head; cd ..
python scripts/seed_database.py       # fictional data, safe to repeat
```

### Gemini (Phase 3)

Add `GEMINI_API_KEY` to `.env` ([details](docs/GEMINI_INTEGRATION.md)).

### Agent workflow (Phase 4)

```powershell
python scripts/setup_checkpointer.py  # LangGraph checkpoint tables (safe to repeat)
```

Use it from Python through `AgentService`
([example](docs/LANGGRAPH_ARCHITECTURE.md#10-example-execution)).

### Agent tools and business rules (Phase 6)

`alembic upgrade head` adds the refund, order item, ticket history and audit tables. Refund and
ticket rules are set in `.env` ([details](docs/AGENT_TOOLS.md)); the defaults are not company
policy, and nothing is auto-approved until you set a limit. Escalations are stored as tickets,
but nobody is notified, so this is not ready for real customers.

### Knowledge base (Phase 5)

Needs the database steps above and a Gemini key:

```powershell
python scripts/ingest_documents.py --samples   # fictional policies, safe to repeat
python scripts/evaluate_rag.py                 # measure retrieval; calibrate the threshold
```

Own documents: `python scripts/ingest_documents.py file.pdf --visibility PUBLIC`
([details](docs/RAG_IMPLEMENTATION.md)). Without `--visibility PUBLIC` they are never used to
answer customers.

### API (Phase 7)

Needs the database steps above. Set `SECRET_KEY` in `.env` (at least 32 characters), give an
account a password, then start the server:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(64))"   # paste into SECRET_KEY
cd backend; alembic upgrade head; cd ..
python scripts/manage_users.py set-password admin@example.com
cd backend
uvicorn app.main:app --reload     # http://127.0.0.1:8000/docs
```

Use one worker process. Details and examples: [docs/API.md](docs/API.md). Swagger UI is at
`/docs` (off in production).

### Web interface (Phase 8)

With the API running, in a second terminal from the repository root:

```powershell
streamlit run frontend/app.py     # http://127.0.0.1:8501
```

Sign in with an account that has a password. Details: [docs/FRONTEND.md](docs/FRONTEND.md).

### Tests

```powershell
pip install -r backend/requirements-dev.txt
python scripts/check.py all    # lint, backend and frontend tests, security audit; no API calls
python scripts/check.py live   # real Gemini calls (needs a key, costs quota)
```

Database tests skip without pgvector. All commands: [docs/TESTING.md](docs/TESTING.md).

## Environment Configuration

Copy `.env.example` to `.env`. **Never commit `.env`**.

| Variable | Description |
|---|---|
| `GEMINI_API_KEY` | Google Gemini API key |
| `GEMINI_MODEL` | Gemini chat model name |
| `GEMINI_EMBEDDING_MODEL` | Gemini embedding model name |
| `GEMINI_TEMPERATURE`, `GEMINI_MAX_OUTPUT_TOKENS`, `GEMINI_TIMEOUT`, `GEMINI_MAX_RETRIES`, `GEMINI_THINKING_LEVEL` | Generation settings |
| `TEST_DATABASE_URL`, `EMBEDDING_DIMENSION` | Test database; pgvector width (768) |
| `DATABASE_URL` | PostgreSQL connection string (`postgresql+psycopg://user:password@host:5432/db`) |
| `RAG_*` | Optional retrieval, chunking and upload limits (see `.env.example`) |
| `AGENT_*`, `CHECKPOINT_*` | Optional workflow limits and checkpoint settings (see `.env.example`) |
| `REFUND_*`, `PAYMENT_*`, `TICKET_*` | Optional business rules ([details](docs/AGENT_TOOLS.md#7-business-rules)) |
| `SECRET_KEY` | JWT signing key, required, at least 32 characters |
| `JWT_ALGORITHM` | JWT algorithm, default `HS256` |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | Token lifetime, default `30` |
| `BACKEND_HOST` / `BACKEND_PORT` | FastAPI bind address, default `127.0.0.1` / `8000` |
| `CORS_ORIGINS`, `API_DOCS_ENABLED`, `LOG_*`, `RATE_LIMIT_*`, `UPLOAD_ALLOWED_TYPES` and other API settings | See [docs/API.md](docs/API.md#3-configuration) |
| `BACKEND_API_URL`, `API_*_TIMEOUT_SECONDS` | Frontend settings ([details](docs/FRONTEND.md#6-configuration)) |
| `APP_ENV` | `development` or `production` |

Production settings and secrets: [docs/ENVIRONMENT_SETUP.md](docs/ENVIRONMENT_SETUP.md).

## Development Phases

| Phase | Name | Status |
|---|---|---|
| 1 | Project Setup & Architecture | Complete |
| 2 | PostgreSQL Database & pgvector | Implemented; tested on an isolated server |
| 3 | Google Gemini Integration | Implemented; live verification pending |
| 4 | Multi-Agent System using LangGraph | Implemented; live verification pending |
| 5 | RAG Implementation | Implemented; live verification pending |
| 6 | Agent Tools & Business Logic | Implemented; live verification pending |
| 7 | FastAPI Backend | Implemented; live verification pending |
| 8 | Streamlit Frontend | Implemented; live verification pending |
| 9 | Testing, Evaluation, Security & Performance | Implemented; live verification pending |
| 10 | Production Deployment, Docker, CI/CD & Final Documentation | Implemented; Docker and CI verification pending |
