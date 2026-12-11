# Project architecture

How the finished system fits together. Component details are in the documents linked at the end.

## 1. Deployment view

```mermaid
flowchart LR
    U[Browser] -->|HTTPS 443| P[Nginx proxy<br/>profile: https]
    subgraph app network
        P -->|/| F[Streamlit frontend<br/>:8501]
        P -->|/api/| B[FastAPI backend<br/>:8000, one worker]
        F -->|HTTP| B
    end
    subgraph data network, internal
        B --> D[(PostgreSQL 18 + pgvector)]
        M[migrate<br/>run on demand] --> D
    end
    B -->|HTTPS| G[Google Gemini API]
    D --- V1[(volume: pgdata)]
    B --- V2[(volume: uploads)]
```

| Component | Reachable from | Published on the host |
|---|---|---|
| `proxy` | Anywhere | 80, 443 (only with `--profile https`) |
| `frontend` | `proxy`, host | `127.0.0.1:8501` |
| `backend` | `proxy`, `frontend`, host | `127.0.0.1:8000` |
| `db` | `backend`, `migrate` | Nothing; its network has no route out |

## 2. Request flow

```mermaid
flowchart TD
    R[Chat message] --> A[FastAPI: token, role, rate limit, size limit]
    A --> S[LangGraph supervisor]
    S --> C[Classification and sentiment]
    S --> T[Order / payment / refund / customer agents<br/>controlled tools]
    S --> K[Knowledge agent<br/>RAG over pgvector]
    S --> H[Human escalation<br/>interrupt and wait]
    T --> W[Response generation<br/>output guard]
    K --> W
    H -->|staff decision| W
    W --> O[Reply, stored in history]
    C -.-> G[Gemini]
    K -.-> G
    W -.-> G
```

- The model classifies and writes text. It never chooses a tool, a customer or an approval.
- Identity comes from the access token. Tools check ownership again.
- A refund above the configured limit (0 by default) waits for a person.

## 3. Data

| Data | Where |
|---|---|
| Accounts, customers, orders, payments, refunds, tickets, audit and agent logs | `public` schema |
| Conversation history | `public.conversations`, `public.messages` |
| Document text and 768-dimension embeddings (HNSW, cosine) | `public.document_chunks` |
| Paused and resumable workflow state | `langgraph` schema |
| Original uploaded files | `uploads` volume |

Alembic manages `public`. The LangGraph library manages `langgraph`. `scripts/migrate.py` runs both.

## 4. Processes and limits

The API runs as **one process**: rate limits and per-conversation locks are held in memory.
Chat turns run on their own thread pool (`CHAT_MAX_CONCURRENCY`). Scaling out needs a shared
store for both first. See the [performance report](../reports/performance_report.md).

## 5. Code layout

| Path | Contents |
|---|---|
| `backend/app/api`, `middleware` | HTTP routes, errors, limits, request log |
| `backend/app/agents`, `workflows` | LangGraph nodes, state, checkpoints |
| `backend/app/tools`, `services`, `repositories` | Business actions, rules, data access |
| `backend/app/rag` | Ingestion and retrieval |
| `backend/app/core` | Settings, security, logging, prompts, production checks |
| `frontend` | Streamlit app; talks to the API over HTTP only |
| `scripts` | Setup, migration, backup, checks |
| `docker`, `Dockerfile`, `docker-compose.yml` | Deployment |

## 6. Further reading

[Agents](AGENT_ARCHITECTURE.md), [workflow](LANGGRAPH_ARCHITECTURE.md),
[tools and rules](AGENT_TOOLS.md), [RAG](RAG_IMPLEMENTATION.md),
[database](DATABASE_ARCHITECTURE.md), [Gemini](GEMINI_INTEGRATION.md), [API](API.md),
[frontend](FRONTEND.md), [deployment](DEPLOYMENT.md), [security](SECURITY_GUIDE.md).
