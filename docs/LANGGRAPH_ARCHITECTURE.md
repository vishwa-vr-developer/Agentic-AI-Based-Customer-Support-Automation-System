# LangGraph Multi-Agent Architecture

> **Status:** implemented in Phase 4, with RAG retrieval (Phase 5,
> [RAG_IMPLEMENTATION.md](RAG_IMPLEMENTATION.md)) and database tools (Phase 6,
> [AGENT_TOOLS.md](AGENT_TOOLS.md)). Tested with a **mocked Gemini API**; no live call has
> been made.

## 1. Architecture

```
caller (FastAPI, see API.md)
   -> services/agent_service.py   AgentService: validation, ownership, locking, resume
        -> workflows/graph.py     compiled StateGraph (thread_id = conversation_id)
             -> agents/*.py       one callable per agent: (state) -> partial update
                  -> Phase 3 services -> Google Gemini
        -> workflows/checkpointing.py   PostgresSaver (schema "langgraph")
        -> workflows/tracing.py         agent_execution_logs (best effort)
```

| Module | Contents |
|---|---|
| `workflows/state.py` | `SupportState`, reducers, `new_turn()` |
| `workflows/nodes.py` | Wraps every agent with timing, tracing and failure fallbacks |
| `workflows/routing.py`, `edges.py` | Conditional-edge functions and graph wiring |
| `workflows/configuration.py` | Limits and checkpoint settings |
| `schemas/agents.py` | Pydantic contracts (decisions, requests, results, escalation, review) |
| `agents/rules.py` | All deterministic keyword rules, in one reviewable file |

## 2. Agent responsibilities

| Agent (node) | Does | Uses Gemini | Waits for |
|---|---|:-:|---|
| `query_classification` | Intent, confidence, entities, missing information | Yes | - |
| `sentiment_analysis` | Sentiment, frustration, urgency (estimates) | Yes | - |
| `supervisor` | Chooses what runs next; evaluates results | No (rules) | - |
| `customer` | The customer's own profile, account status, orders, tickets | No | - |
| `order` | Reads the customer's orders; delivery state from stored values | No | - |
| `payment` | Reads payment records; flags disputes and risk; read-only | No | - |
| `refund` | Checks eligibility; opens refund requests; decides whether approval is needed | Query embedding (policy references) | Payment provider (none) |
| `knowledge_base` | Runs RAG retrieval; collects passages and sources | Query embedding | - |
| `human_escalation` | Structured case; stored as ticket and escalation request | Summary only | - |
| `human_review` | Pauses the graph; reflects the recorded staff decision | No | Staff UI (Phases 7-8) |
| `response_generation` | The one customer reply of a turn | When there is something to explain | - |

The graph has eleven nodes: ten agents plus `human_review`, which is separate so that the
case and the interim reply are checkpointed **before** the graph pauses. The database tools are
optional (`AgentDependencies.tools`); without them the lookup agents report `LOOKUP_PENDING`.
`AgentService()` wires them in by default.

## 3. State schema

One `TypedDict` (`SupportState`), checkpointed per conversation. All values are JSON.

| Group | Fields | Lifetime |
|---|---|---|
| Identity | `conversation_id`, `customer_id`, `turn_id` | set by the service |
| Conversation | `conversation_history` (last 100), `execution_trace` (last 300), `clarification_count`, `failed_turns`, `unanswered_turns` | across turns |
| Message and classification | `user_message`, `classified_intent`, `classification_confidence`, `extracted_entities`, `missing_information` | one turn |
| Sentiment | `customer_sentiment`, `frustration_level`, `anger_level`, `urgency_level`, `sentiment_recommends_escalation` | one turn |
| Supervision | `supervisor_decision`, `selected_agent`, `pending_agents`, `supervisor_steps`, `escalation_required`, `escalation_reason`, `escalation` | one turn |
| Verified data | `order_context`, `payment_context`, `refund_context` | one turn |
| Knowledge | `knowledge_context`, `retrieved_documents` | one turn |
| Results | `agent_results`, `error_messages`, `generated_response`, `response_status`, `response_sources`, `next_steps` | one turn |
| Human review | `requires_human_approval`, `human_review_status`, `human_review` | one turn |

**Reducers.** `conversation_history` and `execution_trace` append (capped). `agent_results`
and `error_messages` append within a turn and are cleared when a node writes `None`, which
`new_turn()` does. Everything else is last-write-wins. Resetting turn fields stops old order
data or routing decisions leaking into a later message.

**Verified data** (`*_context`) is supplied only by trusted backend code. Data carrying another
`customer_id` is discarded, data for a different order than the one asked about is ignored,
and credential fields (card number, CVV, passwords, tokens) are removed before storage.

## 4. Workflow

```mermaid
flowchart TD
    S(["START"]) --> C["query_classification"]
    C --> SA["sentiment_analysis"]
    SA --> SUP{"supervisor"}
    SUP -.-> CU["customer"]
    CU --> SUP
    SUP -.-> O["order"]
    SUP -.-> P["payment"]
    SUP -.-> R["refund"]
    SUP -.-> K["knowledge_base"]
    O --> SUP
    P --> SUP
    R --> SUP
    K --> SUP
    SUP -.-> E["human_escalation"]
    SUP -.-> RG["response_generation"]
    E -.->|"approval required"| H["human_review (interrupt)"]
    E -.->|"no approval needed"| RG
    H --> RG
    RG --> END(["END"])
```

## 5. Routing and conditional edges

Two conditional edges exist:

- `route_from_supervisor` returns `state["selected_agent"]`. An unknown or missing value goes
  to `human_escalation`.
- `route_after_escalation` goes to `human_review` only when approval is required and pending.

Routing is **rule-based** on top of the classification and sentiment signals, so it is
deterministic and a customer message cannot argue it out of a safeguard. Each decision is a
`RoutingDecision(route, plan, reason, needs_clarification, escalate, priority)`.

**First visit, checked in this order:**

| Condition | Result |
|---|---|
| Safety wording (fire, smoke, shock, injury) | Escalate, `CRITICAL` |
| Customer asks for a human | Escalate (`HIGH` if highly frustrated, else `MEDIUM`) |
| Legal or fraud wording | Escalate, `HIGH` |
| Classification failed | Escalate, `MEDIUM` |
| `AGENT_MAX_FAILED_TURNS` failed replies in a row | Escalate, `HIGH` |
| Confidence below threshold | Ask for clarification; escalate after `AGENT_MAX_CLARIFICATIONS` |
| `ACCOUNT_ISSUE` needing verification or a protected action | Escalate (`HIGH` for security incidents) |
| Otherwise | Build a specialist plan |

**Plans by intent:**

| Intent | Plan |
|---|---|
| `ACCOUNT_ISSUE` or `GENERAL_QUERY` about the customer's own account or tickets | customer |
| `ORDER_TRACKING` | order, + payment and/or refund if mentioned |
| `PAYMENT_ISSUE` | payment, + refund if mentioned |
| `REFUND_REQUEST` | payment first if disputed; refund; + knowledge_base when eligibility is unverified |
| `PRODUCT_COMPLAINT` | knowledge_base, + refund if mentioned |
| `TECHNICAL_SUPPORT`, `GENERAL_QUERY`, other `ACCOUNT_ISSUE` | knowledge_base |

**Evaluation after the plan:** escalate if a specialist failed, approval is required, the records
show a high-risk payment or account, a payment is disputed, a highly frustrated customer's issue is still unresolved and urgent (or the model
recommends escalation), a product complaint is urgent and the customer's records resolve nothing
(a help article does not count) or a highly frustrated product complaint is unresolved, or the
knowledge base found nothing for the second time in a row. Otherwise respond.
Sentiment alone never escalates.

**Conditional routing examples:**

| Message (classified intent) | Path after the three entry nodes |
|---|---|
| "Where is order ORD-1001?" (order) | order -> supervisor -> response |
| "What are your opening hours?" (general) | knowledge_base -> supervisor -> response |
| "Where is it? I was charged and want my money back" (order) | order -> payment -> refund (each via supervisor) -> escalation -> ... |
| "I want to speak to a real person" | human_escalation -> response |
| "that thing" (low confidence) | response (clarifying question) |

**Loop protection:** `AGENT_MAX_SUPERVISOR_STEPS` (default 8) forces escalation, and
`AGENT_RECURSION_LIMIT` (default 25) stops the graph with a safe `FAILED` reply. The longest
normal path is about 11 steps.

## 6. Human in the loop

Approval is required for a **new refund request** that the business rules do not approve
automatically (by default they approve nothing). See [AGENT_TOOLS.md](AGENT_TOOLS.md#6-human-approval)
for the records written before and after the pause.

1. `human_escalation` stores the case and an interim reply ("submitted for review; nothing has
   been refunded").
2. `human_review` calls `interrupt()`. The checkpoint is saved and the call returns
   `AWAITING_HUMAN_REVIEW`.
3. Messages sent while a review is pending get a "still under review" reply; the graph does not
   run, so the pending step cannot be skipped or overwritten.
4. `AgentService.resume_human_review(conversation_id, HumanDecision)` accepts only
   `SUPPORT_AGENT` or `ADMIN`. The node checks the role again; an invalid decision is a rejection.
5. The decision is recorded and a fixed reply is sent. **Approval is not execution:** no refund
   or payment is made by this system.

Escalations that need no approval (for example "talk to a human") do not pause the graph.

With the database tools, the reviewer must also be an active staff user in the database. The API
takes `reviewer_id` from the authenticated session, never from the request body, and resumes
through `AgentService.decide_approval`, which does nothing unless the conversation is paused for
exactly that request ([API.md](API.md#approvals)).

Case priorities are `LOW/MEDIUM/HIGH/CRITICAL` and statuses `PENDING/ASSIGNED/IN_PROGRESS/RESOLVED`.
These differ from the database enums; `to_ticket_priority()` maps the priority when the case is
stored.

## 7. Checkpointing

- `PostgresSaver` from `langgraph-checkpoint-postgres`, with a psycopg connection pool.
- Tables live in schema `CHECKPOINT_SCHEMA` (default `langgraph`) of the application database.
  Alembic and SQLAlchemy only manage `public`, so they do not touch each other.
- `thread_id` = `conversation_id`. State survives process restarts.
- Setup: `python scripts/setup_checkpointer.py` (idempotent; also runs on first use).
- If PostgreSQL is unavailable a `CheckpointError` is raised. There is no in-memory fallback.
- The synchronous saver is used because psycopg async does not work with the default Windows
  event loop. `aprocess_customer_message()` and `aresume_human_review()` run in a worker thread.
- Calls for one conversation are serialised **within one process**. Multiple worker processes
  will need a database-level lock.
- Checkpoints hold conversation text (with cards, keys and passwords masked). A retention
  policy is not implemented.

## 8. Error handling

| Failure | Behaviour |
|---|---|
| Gemini error or invalid structured output in classification | No guessing; escalate |
| Same in sentiment | Continue without a tone signal |
| Same in escalation summary | Fallback summary; case still created |
| Same in response generation | Safe apology, status `FAILED`; escalate if repeated |
| Unexpected exception in any agent | Contained by the node wrapper with a safe fallback; if the review step fails, the stored staff decision stands and the reply states no outcome |
| Unknown route | Escalate |
| Recursion limit or checkpoint failure during a run | Safe `FAILED` reply |
| Checkpoint unreadable | `CheckpointError` to the caller |
| Resume with nothing pending, or by a non-staff role | `HumanReviewError` |
| Another customer's conversation | `ConversationAccessError` |

Gemini retries happen only in the Phase 3 client; the graph adds none. Stored error records
hold the exception type and, for application errors only, their safe message.

## 9. Tracing

Every node appends `{turn_id, agent, status, started_at, duration_ms, decision, error}` to
`execution_trace`. `decision` holds routing metadata only (intent, route, plan, priority,
status), never message text.

`get_execution_trace()` and `get_conversation_state()` require a staff role. The customer-facing
`AgentResponse` contains no trace, errors or routing reasons.

With the default wiring, events are also written to `agent_execution_logs`, once each, with the
tool calls of the step in `metadata.tools`. The agent service creates the `conversations` row and
stores both sides of the chat in `messages`. Without the tables the recorder logs one warning and
disables itself.

## 10. Example execution

Actual output of a Phase 4 run with mocked Gemini, in-memory checkpoints and no retriever
(message: "I want a refund for ORD-1001", then a staff approval):

```
query_classification  SUCCESS  intent=REFUND_REQUEST confidence=0.95
sentiment_analysis    SUCCESS  sentiment=NEGATIVE frustration=MEDIUM_FRUSTRATION
supervisor            SUCCESS  route=refund plan=['refund', 'knowledge_base'] reason=Plan for intent REFUND_REQUEST
refund                SUCCESS  status=LOOKUP_PENDING
supervisor            SUCCESS  route=knowledge_base plan=['refund', 'knowledge_base'] reason=Continue the specialist plan
knowledge_base        SUCCESS  status=RETRIEVAL_UNAVAILABLE
supervisor            SUCCESS  route=human_escalation plan=[] reason=Refund requires human approval
human_escalation      SUCCESS  priority=HIGH approval=True
--- graph paused; staff decision submitted ---
human_review          SUCCESS  review=APPROVED
response_generation   SUCCESS  response_status=REVIEW_COMPLETED
```

Calling the service:

```python
service = AgentService()  # PostgreSQL checkpoints, settings from .env
result = service.process_customer_message(
    conversation_id=conversation_id, customer_id=customer_id, message=text
)
if result.awaiting_human_review:
    ...  # later, from an authenticated staff action:
    service.resume_human_review(conversation_id, HumanDecision(
        approved=False, reviewer_id=staff_id, reviewer_role=UserRole.SUPPORT_AGENT))
service.close()
```

## 11. Known limitations

- **Nobody is notified of an escalation yet.** It is stored as a ticket that staff see on the
  [web pages](FRONTEND.md) and through the API, but nothing alerts them or the customer. Replies
  therefore tell the customer where to look instead of promising contact. Do not expose this to
  real customers until someone is watching that queue.
- Keyword rules are English only.
- The knowledge-base answer is written by the response node, not by the knowledge agent, so each
  turn has exactly one customer-facing generation.
