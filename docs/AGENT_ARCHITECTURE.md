# Multi-Agent Architecture

> **Status:** Orchestration and agents are implemented (Phase 4), with RAG retrieval (Phase 5)
> and database tools (Phase 6, [AGENT_TOOLS.md](AGENT_TOOLS.md)), exposed over HTTP in Phase 7
> ([API.md](API.md)), with a web interface in Phase 8 ([FRONTEND.md](FRONTEND.md)).
> Implementation details:
> [LANGGRAPH_ARCHITECTURE.md](LANGGRAPH_ARCHITECTURE.md).
> Diagram: [LangGraph multi-agent workflow](diagrams/02_langgraph_workflow.md)

## 1. Principles

- **LangGraph** owns orchestration and shared state. Agents never call each other directly.
- **Supervisor routes intelligently.** A query only runs the agents it needs. A simple
  "where is my order?" must not trigger the refund, payment or RAG agents.
- **Agents are narrow.** Each has one responsibility, a small set of tools and a typed
  input/output contract.
- **Tools, not guesses.** Facts about orders/payments/refunds come from database tools;
  policy facts come from RAG. The LLM does not invent them.
- **Identity is fixed by the API layer.** `customer_id` is placed in state by FastAPI
  from the JWT; agents cannot change it.
- **Humans approve risky actions.** Anything outside policy limits pauses the graph.

## 2. Agent Catalogue

| # | Agent | Implemented now | Still to come |
|---|---|---|---|
| 1 | Query Classification | Intent (seven categories), confidence, entities | - |
| 2 | Supervisor / Routing | Rule-based plan, result evaluation, loop guard | - |
| 3 | Order Management | Order status, items, tracking, delivery state | Shipping integration (none) |
| 4 | Payment | Payment records, masked; dispute and risk detection; read-only | Payment provider (none) |
| 5 | Refund Management | Eligibility, refund requests, approval requirement | Payment provider (none) |
| 6 | Knowledge Base | pgvector retrieval over `PUBLIC` documents, source references | - |
| 7 | Sentiment Analysis | Runs for **every** message; informs tone and escalation | - |
| 8 | Response Generation | Templates for risky cases, grounded generation otherwise | - |
| 9 | Human Escalation | Structured case, ticket and escalation records, interrupt/resume, staff queue API and screens ([FRONTEND.md](FRONTEND.md)) | Staff notification |
| 10 | Customer | The customer's own profile, account status, orders and tickets | - |

## 3. Communication and workflow

Agents communicate only through the shared state and return partial updates. Specialists
always return to the Supervisor, which uses conditional edges to pick the next node. State
is checkpointed in PostgreSQL per conversation. See
[LANGGRAPH_ARCHITECTURE.md](LANGGRAPH_ARCHITECTURE.md) for the state schema, routing tables,
error handling and tracing.

## 4. Human Approval Requirements

- Every new refund request needs staff approval unless it is ineligible or passes the configured
  automatic-approval rules. The default limit is zero, so nothing is approved automatically.
- Approval records a decision. It never executes a refund.
- Explicit requests for a human, safety, legal or fraud concerns, payment disputes, protected
  account actions and unresolved high-risk cases are escalated.
