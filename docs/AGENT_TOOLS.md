# Agent Tools and Business Logic

> **Status (Phase 6):** implemented and tested against real PostgreSQL with pgvector, with a
> **mocked Gemini API**. Phase 7 exposes these tools over HTTP ([API.md](API.md)), and Phase 8
> adds the screens ([FRONTEND.md](FRONTEND.md)). There is no payment-provider or shipping
> integration. The shared development database is not migrated yet (pgvector is missing).

## 1. Architecture

```
agents/*            decide which tool to call, from server-side state only
  -> tools/*        validate input, one transaction per call, return a ToolResult
       -> services/ business rules: refund, approval, ticket, order
            -> repositories/   the only place queries are built (SQLAlchemy)
                 -> models/ -> PostgreSQL
```

| Layer | Files | Rule |
|---|---|---|
| Tools | `tools/{customer,order,payment,refund,ticket,approval,conversation}_tools.py`, `toolkit.py` | Never raise; never return raw database errors |
| Inputs / outputs | `tools/inputs.py`, `tools/views.py` | Pydantic validation; only the fields a caller needs |
| Business logic | `services/{refund,approval,ticket,order}_service.py` | Raise typed errors; never commit |
| Repositories | `repositories/{customer,order,payment,refund,ticket,conversation,audit}_repository.py` | Never commit |
| Authorization | `core/authorization.py` | `Actor` and ownership checks |
| Configuration | `core/business_rules.py` | Thresholds and transition tables |

The language model never writes SQL and never chooses a tool. Agents call fixed tools; the only
values taken from a customer message are identifiers (grounded in the text by the classifier),
a refund reason found by keyword rules, and an amount that literally appears in the message.

## 2. Data model

Diagram: [entity relationship diagram](diagrams/04_database_erd.md).

| Entity asked for | Table | Phase 6 change |
|---|---|---|
| Customer | `customers` | none |
| Product | `products` | none |
| Order | `orders` | `delivered_at`, `cancelled_at` |
| OrderItem | `order_items` | new; name and price copied at purchase |
| Payment | `payments` | model refuses card numbers |
| Refund | `refunds` | new |
| SupportTicket | `support_tickets` | status `ESCALATED`; history in new `ticket_events` |
| Conversation | `conversations` | now written by the agent service |
| ConversationMessage | `messages` (existing model reused) | now written by the agent service |
| AgentExecutionLog | `agent_execution_logs` | `metadata.tools` records tool outcomes |
| Approval / escalation | `escalation_requests` | `conversation_id`, `requires_approval`, `context`, `idempotency_key`, `decided_by_id` |
| Audit trail | `audit_logs` | new; identifiers and codes only |

Orders 1-N items, payments and refunds. A refund points to its order, payment, customer and
(optionally) conversation and approval request. A ticket 1-N events and escalation requests.

Database safeguards: at most **one open refund per order** (partial unique index); a
`COMPLETED` refund needs a provider reference; internal notes cannot be marked visible;
unique idempotency keys; money is `NUMERIC(12,2)`.

## 3. Tools

Every call takes an `Actor` first. A customer actor can only reach its own records. A staff
actor is re-checked in the database (exists, active, staff role) on every call.

| Agent | Tool methods |
|---|---|
| Customer | `customers.get_profile`, `find_by_email`, `get_account_status`, `get_order_history`, `get_ticket_history` |
| Order | `orders.get_order`, `get_status`, `get_items`, `get_shipping`, `list_orders` (staff: `update_status`) |
| Payment | `payments.get_payment`, `get_for_order`, `list_payments` |
| Refund | `refunds.check_eligibility`, `request_refund`, `get_refund`, `list_refunds` (staff: `change_status`) |
| Human Escalation | `approvals.open_case`, `decide`, `list_pending`; `tickets.create_ticket`, `get_ticket`, `list_tickets`, `update_status`, `update_priority`, `assign`, `add_internal_note`, `add_message`, `escalate`, `get_history` |
| Knowledge Base | the Phase 5 retrieval service (unchanged) |
| Agent service | `conversations.record_message`, `get_messages` |

Result statuses: `OK`, `NOT_FOUND`, `DENIED`, `INVALID_INPUT`, `CONFLICT`, `ERROR`. Someone
else's order is `NOT_FOUND`, exactly like a missing one.

### Examples

Real output on the seeded (fictional) data.

```python
tools = SupportTools.create()
me = Actor.customer(customer_id)          # from authentication, never from the request body
tools.orders.get_order(me, order_number="ORD-2026-1002")
```

```json
{"tool": "order.get", "status": "OK", "data": {
  "order_number": "ORD-2026-1002", "status": "SHIPPED", "delivery_state": "IN_TRANSIT",
  "total_amount": "4298.00", "currency": "INR", "ordered_at": "2026-12-05T09:41:18.745815+05:30",
  "tracking_number": "TRK-100002", "estimated_delivery": "2026-12-10", "delivered_at": null,
  "items": [{"product_name": "Smart Fitness Band", "quantity": 1, "unit_price": "2999.00"},
            {"product_name": "USB-C Fast Charger 65W", "quantity": 1, "unit_price": "1299.00"}]
}, "message": ""}
```

`payments.get_for_order(me, order_number="ORD-2026-1002")` returns `data`:

```json
{"payments": [{"payment_id": "2dd21b90-2016-4bbd-966f-a11fcf6d117a", "order_number": "ORD-2026-1002",
   "transaction_reference": "PAY-A1002", "method": "UPI", "status": "COMPLETED",
   "outcome": "SUCCESSFUL", "amount": "4298.00", "currency": "INR",
   "transaction_date": "2026-12-05T09:41:18.745815+05:30"}],
 "risk_flags": []}
```

`refunds.request_refund(me, "ORD-2026-1001", reason_code="DEFECTIVE_ITEM", idempotency_key=...)`:

```json
{"created": true, "eligibility": "ELIGIBLE", "blockers": [], "review_reasons": [], "policy_sources": [],
 "refund": {"refund_number": "RFD-2026-81A6EFC3", "order_number": "ORD-2026-1001",
   "status": "PENDING_APPROVAL", "amount": "4999.00", "currency": "INR",
   "reason_code": "DEFECTIVE_ITEM", "requested_at": "2026-12-08T09:42:41.057445+05:30",
   "decided_at": null, "money_returned": false}}
```

`customers.get_profile(me, customer_id)` masks contact details (`"a***@example.com"`,
`"***0101"`). Asking for another customer's profile:

```json
{"tool": "customer.get_profile", "status": "DENIED", "data": null,
 "message": "Access to another customer's records is not allowed"}
```

Delivery states are derived from stored values only. `DELAYED` means the stored estimated date
has passed. A missing tracking number or date stays `null`.

## 4. Refunds

### Eligibility (separate from approval)

| Outcome | When | Effect |
|---|---|---|
| `NOT_ELIGIBLE` | No successful payment, already refunded, a refund already open, invalid amount | No record is created |
| `REVIEW_REQUIRED` | Outside the window; reason missing or not allowed; no delivery date; order not delivered, cancelled or returned; conflicting information; claimed or detected duplicate charge; many recent requests; rejected before | `PENDING_APPROVAL` |
| `ELIGIBLE` | Within the configured rules | `PENDING_APPROVAL`, or `APPROVED` if the automatic rules all pass |

Automatic approval needs **all** of: `ELIGIBLE`, a reason in `REFUND_AUTO_APPROVAL_REASONS`,
amount at most `REFUND_AUTO_APPROVAL_LIMIT`, matching currency, and a retrieved policy passage.
The default limit is `0`, so **nothing is approved automatically** until you set it.

Retrieved policy passages are stored as references for the reviewer. Their text never changes a
decision; only the configured rules and database records do.

A delivered order whose payment is still pending (for example cash on delivery) creates an
approval request but no refund record, because there is no confirmed payment to refund.

### Lifecycle

```mermaid
stateDiagram-v2
    [*] --> REQUESTED
    REQUESTED --> PENDING_APPROVAL
    REQUESTED --> APPROVED: automatic rules
    REQUESTED --> REJECTED
    PENDING_APPROVAL --> APPROVED: staff
    PENDING_APPROVAL --> REJECTED: staff
    APPROVED --> PROCESSING: staff
    PROCESSING --> COMPLETED: payment provider only
    PROCESSING --> FAILED: payment provider only
    FAILED --> PROCESSING: staff
    FAILED --> REJECTED: staff
```

**No payment provider is integrated**, so no code path can reach `COMPLETED` or `FAILED` in the
running system, and no reply says money was returned.

Duplicates are stopped three ways: the order row is locked while a request is evaluated, an
idempotency key returns the original record, and a unique index allows one open refund per order.

## 5. Tickets

```mermaid
stateDiagram-v2
    [*] --> OPEN
    OPEN --> IN_PROGRESS
    OPEN --> ESCALATED
    IN_PROGRESS --> WAITING_FOR_CUSTOMER
    WAITING_FOR_CUSTOMER --> IN_PROGRESS: customer replies
    IN_PROGRESS --> ESCALATED
    ESCALATED --> IN_PROGRESS
    ESCALATED --> RESOLVED
    IN_PROGRESS --> RESOLVED
    RESOLVED --> IN_PROGRESS: reopen
    RESOLVED --> CLOSED
    CLOSED --> [*]
```

The full table is `TICKET_TRANSITIONS` in `core/business_rules.py`. Priorities are `LOW`,
`MEDIUM`, `HIGH`, `URGENT`; new tickets get theirs from the category rule.

- Customers can open, read, message and escalate **their own** tickets. Status, priority,
  assignment and internal notes are staff only.
- Every change appends a `ticket_events` row with who did it. Customers see only customer-visible
  entries; internal notes and resolution notes are staff only.
- `assign` without an agent id picks the active support agent with the fewest open tickets.
  There is no availability or shift information.

## 6. Human approval

```mermaid
sequenceDiagram
    participant C as Customer
    participant G as LangGraph
    participant DB as PostgreSQL
    participant S as Staff
    C->>G: "Refund ORD-1, it is broken"
    G->>DB: refund (PENDING_APPROVAL)
    G->>DB: ticket + escalation request (requires_approval)
    G-->>C: "submitted for review, nothing refunded"
    Note over G: interrupt(), state kept by the PostgreSQL checkpointer
    S->>G: resume_human_review(decision)
    G->>DB: verify reviewer, record decision, move refund
    G->>G: resume the same thread
    G-->>C: approved (not yet processed) / not approved
```

- The records are written **before** the pause. If that fails, the customer is told the request
  could not be logged, and the service stores it when a decision is submitted.
- The decision is recorded **before** the graph resumes. If recording fails, the request stays
  pending. Repeating the same decision is harmless; a different one is refused.
- A refund attached to an open approval request cannot be approved or rejected around it.
- While paused, new messages do not run the graph. Interruption is never approval.

**Which cases pause the graph.** Every refund that is not automatically approved (above the
limit, outside the rules, conflicting or incomplete). Other cases that need a person - safety,
legal or fraud wording, payment disputes, duplicate charges or repeated payment failures found
in the data, protected or inactive accounts, failed lookups - create a ticket and escalation
request **without** pausing: there is no automated action to approve, and the system takes none.

## 7. Business rules

All defaults are **development defaults, not company policy**.

| Variable | Default |
|---|---|
| `REFUND_WINDOW_DAYS` | 10 |
| `REFUND_DEFECTIVE_WINDOW_DAYS` (defective, damaged, wrong item) | 30 |
| `REFUND_AUTO_APPROVAL_LIMIT` | 0 (off) |
| `REFUND_AUTO_APPROVAL_CURRENCY` | INR |
| `REFUND_AUTO_APPROVAL_REASONS` (comma separated) | ORDER_CANCELLED |
| `REFUND_AUTO_APPROVAL_REQUIRES_POLICY` | True |
| `REFUND_ALLOWED_REASONS` (comma separated) | all except OTHER, UNSPECIFIED |
| `REFUND_RECENT_REQUEST_LIMIT` / `_DAYS` | 3 / 90 |
| `PAYMENT_FAILED_ATTEMPTS_THRESHOLD` | 3 |
| `TICKET_CATEGORY_PRIORITIES` (JSON) | payment and account HIGH, other LOW, rest MEDIUM |
| `APPROVAL_EXPIRY_HOURS` (older approvals can only be rejected; 0 = never) | 168 |

Order, ticket and refund transition tables are constants in the same module.

## 8. Security

- Ownership is part of every query; customer identity comes from the authenticated caller.
- Tool inputs are validated; identifiers are pattern-checked; queries are parameterised.
- Card numbers are masked in messages and tickets and refused by the payment model. Payment
  method labels are masked on output. No CVV, password or gateway secret is stored.
- Payment views, refund changes, ticket changes, decisions and denied calls are audited.
- Logs hold tool name, outcome, actor type and timing only.
- Refund outcomes are worded by code. The response model gets verified records, never the
  reviewer-only findings.
- This layer trusts the caller that constructs `Actor`, `customer_id` and `reviewer_id`. The
  API builds them from the login ([API.md](API.md#5-authorization-rules)); any other caller must
  do the same.

## 9. Migrations and tests

Migration `c7d2e4f6a1b9` is additive. Downgrading it drops the new tables and columns with their
data and turns `ESCALATED` tickets into `IN_PROGRESS`.

```powershell
cd backend
alembic upgrade head          # needs pgvector (DATABASE_ARCHITECTURE.md)
cd ..; python scripts/seed_database.py
cd backend
pytest                        # database tests need pgvector on TEST_DATABASE_URL, else they skip
pytest tests/integration tests/agents/test_tools_graph.py   # see TESTING.md
```

Seeded orders created by an earlier seed run have no `delivered_at`, so refunds on them go to
review ("delivery date unknown") rather than guessing.

## 10. Known limitations

- No payment provider: approved refunds stay `APPROVED` or `PROCESSING`.
- No shipping integration: statuses and dates change only through staff `update_status`.
- Nobody is notified of new escalations. Staff have to look at the ticket and approval pages
  ([FRONTEND.md](FRONTEND.md)) or poll `GET /api/v1/approvals/pending` and `GET /api/v1/tickets`.
- Staff decisions taken with `refunds.change_status` or ticket tools do not message the customer.
- Refund reason detection is English keywords; an unrecognised reason goes to review.
- Retrieval runs once for the refund check and again for the knowledge agent (two embedding calls).
- Conversation recording is best effort during a database outage.
- The amount the classifier reports is used only if that number is in the message; it could still
  be a price the customer mentioned, which would then request a partial refund (reviewed by staff
  unless automatic approval is enabled).
