# System Architecture

> **Status (2026-12-08):** Target design. Implemented so far: database models and migrations
> (not yet applied to the development database), Gemini services, the LangGraph workflow, RAG,
> the agent database tools ([AGENT_TOOLS.md](AGENT_TOOLS.md)), the FastAPI backend
> ([API.md](API.md)) and the Streamlit frontend ([FRONTEND.md](FRONTEND.md)). Deployment is not
> implemented. See [PROJECT_PROGRESS.md](../PROJECT_PROGRESS.md).
> Diagram: [Overall system architecture](diagrams/01_system_architecture.md)

## 1. Overview

The **Agentic AI-Based Customer Support Automation System** lets customers resolve support
issues (orders, payments, refunds, policy questions) through a chat interface. A LangGraph
multi-agent workflow, powered by Google Gemini, understands each request, fetches the
relevant data from PostgreSQL, retrieves company knowledge through RAG, and produces a
grounded response. Issues the AI should not decide alone are escalated to human staff.

## 2. Mandatory Technology Stack

| Layer | Technology |
|---|---|
| Language | Python 3.11+ |
| Multi-agent orchestration | LangGraph |
| LLM and embeddings | Google Gemini |
| Relational database | PostgreSQL |
| Vector database | PostgreSQL + pgvector extension (no ChromaDB, no Pinecone) |
| Backend | FastAPI |
| Frontend | Streamlit |
| RAG framework | LangChain |
| ORM / migrations | SQLAlchemy / Alembic |
| Testing | Pytest |
| Deployment | Docker and Docker Compose |

## 3. End-to-End Request Flow

1. The **customer** interacts with the **Streamlit** frontend.
2. Streamlit sends an HTTP request to **FastAPI**.
3. FastAPI **authenticates** the caller (JWT) and **validates** the payload (Pydantic).
4. FastAPI hands the request to the service layer, which invokes the **LangGraph** workflow.
5. LangGraph **orchestrates specialized agents**; **Google Gemini** provides language
   understanding (classification, sentiment, reasoning) and response generation.
6. Agents read customer, order, payment and ticket data from **PostgreSQL** through tools.
7. The **Knowledge Base Agent** retrieves relevant documents through **RAG**.
8. **PostgreSQL with pgvector** stores and searches document embeddings.
9. The **Response Generation Agent** writes the final customer-facing reply.
10. FastAPI returns the response to Streamlit, which displays it.
11. **Human support staff** review escalated issues through the Streamlit admin interface
    (which also talks to FastAPI, never directly to the database).

## 4. Components and Responsibilities

### 4.1 Streamlit Frontend (`frontend/`)
- Customer chat, dashboard, order tracking and ticket views.
- Admin / support-staff pages: ticket queue, approvals, knowledge base management.
- Details: [FRONTEND.md](FRONTEND.md).
- **Only** communicates with the backend over HTTP (HTTPX). Holds no business logic,
  no database access and no API keys other than the user's own session token.

### 4.2 FastAPI Backend (`backend/app/`)
| Package | Responsibility |
|---|---|
| `api/` | HTTP endpoints, dependency injection, error format |
| `middleware/` | Request id and logging, body size limit, rate limiter |
| `core/` | Settings (Pydantic Settings), security, logging, exceptions |
| `schemas/` | Pydantic request/response models |
| `models/` | SQLAlchemy ORM models |
| `repositories/` | Data access used by the business services |
| `database/` | Engine, session management, Alembic integration |
| `services/` | Business use-cases called by routes (chat, tickets, documents) |
| `agents/` | LangGraph agent node implementations |
| `workflows/` | LangGraph graph definition, shared state, routing logic |
| `tools/` | Database-backed tools the agents call (orders, payments, refunds, tickets) |
| `rag/` | Document loading, chunking, embedding, retrieval |
| `main.py` | FastAPI application factory / entry point |

Responsibilities: authentication and role-based authorization (customer, support agent,
admin), input validation, invoking the workflow, persisting conversations and logs, and
enforcing that customers can only access **their own** data.

### 4.3 LangGraph Orchestration (`workflows/`, `agents/`)
Runs a stateful graph of specialized agents with a central Supervisor that routes each
query only to the agents it needs. Supports human-in-the-loop interruption for approvals,
with conversation state checkpointed in a `langgraph` schema of the same PostgreSQL database.
Entry point: `services/agent_service.py`. See
[LANGGRAPH_ARCHITECTURE.md](LANGGRAPH_ARCHITECTURE.md).

### 4.4 Google Gemini
- **LLM**: intent classification, sentiment analysis, tool-use decisions, response writing.
- **Embeddings**: document chunks (ingestion) and customer questions (retrieval).
- Accessed through the official `google-genai` SDK in reusable services (LangChain adapters
  exist for RAG), so models can be changed via configuration (`GEMINI_MODEL`,
  `GEMINI_EMBEDDING_MODEL`). See [GEMINI_INTEGRATION.md](GEMINI_INTEGRATION.md).

### 4.5 PostgreSQL with pgvector
- One database for **both** relational data and vector embeddings.
- Relational tables hold customers, orders, payments, tickets, conversations, logs.
- `document_chunks` holds chunk text plus a pgvector `vector` embedding column.
- See [DATABASE_ARCHITECTURE.md](DATABASE_ARCHITECTURE.md).

### 4.6 RAG Subsystem (`rag/`)
Ingests company documents and serves similarity search for the Knowledge Base Agent.
See [RAG_ARCHITECTURE.md](RAG_ARCHITECTURE.md).

### 4.7 Human Support Interface
Staff see a queue of escalation requests with the conversation history, the agents'
findings and the reason for escalation. They can approve/reject sensitive actions
(e.g. large refunds), reply to the customer, and resolve tickets.

## 5. Cross-Cutting Concerns

| Concern | Approach |
|---|---|
| Secrets | Loaded from environment / `.env` via Pydantic Settings; never hardcoded or committed |
| Authentication | JWT bearer tokens; role (customer / support / admin) read from the database on each request |
| Authorization | Data access scoped by `customer_id` derived from the token, never from user input |
| Observability | Every agent step recorded in `agent_execution_logs`; structured application logging |
| Error handling | Custom exception hierarchy; agent/LLM failures degrade to escalation, not a crash |
| Safety | Money-affecting actions gated by policy limits and human approval; responses grounded in tool results and retrieved documents |
| Testing | Pytest unit tests (tools, services), integration tests (API + DB), mocked-LLM workflow tests |
| Deployment | Docker Compose: `postgres` (pgvector image), `backend`, `frontend` |

## 6. Planned Deployment Topology

```
[ Browser ] -> [ Streamlit :8501 ] -> [ FastAPI :8000 ] -> [ PostgreSQL + pgvector :5432 ]
                                              |
                                              +-> [ Google Gemini API (external) ]
```

## 7. Key Design Decisions

1. **Single database** (PostgreSQL + pgvector) keeps transactions, relational integrity and
   vector search together, avoiding a second datastore.
2. **Frontend never touches the database or Gemini**; all access goes through FastAPI so
   authentication, authorization and auditing are enforced in one place.
3. **Supervisor-based routing** instead of a fixed pipeline controls cost and latency.
4. **Human approval is a first-class workflow state**, not an afterthought.
5. **Identity comes from the JWT**, so the AI can never be tricked (by prompt injection or
   a crafted message) into reading another customer's data.
