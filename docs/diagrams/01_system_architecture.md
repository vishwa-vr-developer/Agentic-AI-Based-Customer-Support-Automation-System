# Diagram A – Overall System Architecture

See [SYSTEM_ARCHITECTURE.md](../SYSTEM_ARCHITECTURE.md) for the component descriptions.

```mermaid
flowchart TB
    subgraph Users["Users"]
        CUST["Customer"]
        STAFF["Human Support Staff / Admin"]
    end

    subgraph FE["Frontend - Streamlit"]
        CHAT["Customer chat and dashboard"]
        ADMIN["Admin and escalation review interface"]
    end

    subgraph BE["Backend - FastAPI"]
        API["REST API routes"]
        AUTH["JWT authentication and role-based authorization"]
        VAL["Pydantic request validation"]
        SVC["Service layer"]
    end

    subgraph ORCH["Orchestration - LangGraph"]
        GRAPH["Multi-agent workflow and shared state"]
        AGENTS["Specialized agents and tools"]
    end

    subgraph AI["Google Gemini"]
        LLM["Gemini LLM"]
        EMB["Gemini embeddings"]
    end

    subgraph DB["PostgreSQL with pgvector"]
        REL[("Relational tables: customers, orders, payments, tickets, conversations")]
        VEC[("Vector table: document_chunks")]
    end

    CUST --> CHAT
    STAFF --> ADMIN
    CHAT -->|"HTTP and JSON"| API
    ADMIN -->|"HTTP and JSON"| API
    API --> AUTH
    AUTH --> VAL
    VAL --> SVC
    SVC --> GRAPH
    GRAPH --> AGENTS
    AGENTS -->|"prompts"| LLM
    AGENTS -->|"embed question"| EMB
    AGENTS -->|"SQLAlchemy tools"| REL
    AGENTS -->|"similarity search"| VEC
    SVC --> REL
    SVC -->|"document ingestion"| EMB
    SVC -->|"store embeddings"| VEC
    GRAPH -->|"final response"| SVC
    SVC --> API
    API -->|"response"| CHAT
    GRAPH -.->|"escalation request"| REL
    REL -.->|"pending escalations"| ADMIN
```
