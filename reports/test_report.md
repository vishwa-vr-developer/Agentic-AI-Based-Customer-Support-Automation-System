# Test report (Phase 9)

Date: 2026-12-08. Windows 11, Python 3.13.17, PostgreSQL 18 with pgvector 0.8.7.

**All automated tests pass. None of them calls the real Gemini API**: no API key is configured,
so everything involving a model uses a scripted stand-in. Related reports:
[agents](agent_evaluation.md), [RAG](rag_evaluation.md), [security](security_audit.md),
[performance](performance_report.md). How to run: [docs/TESTING.md](../docs/TESTING.md).

## 1. Results

| Run | Passed | Failed | Skipped | Not selected (live) |
|---|---|---|---|---|
| Backend, isolated PostgreSQL with pgvector | 620 | 0 | 0 | 15 |
| Backend, default `.env` (development server, no pgvector) | 298 | 0 | 322 | 15 |
| Frontend page tests (`frontend/tests`) | 77 | 0 | 0 | 0 |
| Live Gemini tests (`--live`) | 0 | 0 | 15 | - |
| Browser, stand-in model (Edge) | 21 checks | 0 | - | - |
| Browser, unmodified backend without a key | 19 checks | 0 | - | - |

On the development server, more than half the backend tests **skip**, because it does not have
pgvector. A green run there does not cover the database.

| Folder (`backend/tests/`) | Tests |
|---|---|
| `unit` | 125 |
| `integration` (database, business rules, reliability) | 133 |
| `agents` | 134 |
| `rag` | 87 |
| `api` | 81 |
| `security` | 31 |
| `performance` | 15 |
| `frontend` (pages against the real API) | 10 |
| `evaluation` (plus 15 live tests) | 4 |

**Coverage** of `backend/app` (statements and branches): **95%** (6,773 statements, 261 missed).
Lowest: `database/connection.py` 67% and `services/health_service.py` 68% (failure branches).
Frontend and script coverage was not measured.

Lint (`ruff`, error and layout rules, 150 columns): clean. No automatic formatter is applied.

## 2. Reliability

| Failure | Behaviour verified |
|---|---|
| PostgreSQL unavailable | Safe `503`; no connection details; checkpointer refuses to fall back to memory |
| Gemini outage | Case handed to a person; 4 attempts in total (was 12, one retry series per agent) |
| Gemini rate limit (429) | Safe failure message, no provider text |
| Embedding or retrieval failure | Conversation continues and escalates |
| An agent or graph step crashes | Safe end state; nothing approved |
| Refund transaction fails | Rolled back, no partial record |
| Same refund request retried | Created once (idempotency key) |
| Approval left pending | State kept in PostgreSQL; resumes after a restart |
| Chat time limit | `504` with advice to check before resending |
| Upload fails | Document marked failed; no configuration detail returned |

Financial operations are never retried automatically.

## 3. Observability

Added in this phase: the request id appears in every log line, in agent execution logs and in
audit rows, so one request can be followed through all three; retrieval logs record embedding
and search time. Already present: request method, route, status and duration; approval audit
records; redaction of keys, tokens, passwords and card numbers.

There is no metrics or error-tracking service; the logs are the only record.

## 4. Defects found and fixed in this phase

| Defect | Found by |
|---|---|
| Asking *whether* a refund was possible opened a refund request | Agent evaluation |
| Several safety, legal, account and "I want a person" messages got an automated answer | Agent evaluation |
| An urgent product complaint was answered with a help article instead of reaching a person | Code review |
| A crash after a staff approval could tell the customer it was rejected | Failure tests |
| A Gemini outage was retried separately by each agent | Failure tests |
| A drafted reply could claim a completed refund or action, or expose instructions | Response-quality tests |
| A flood of new keys reset the rate limiter | Security tests |
| NUL characters in input were not refused | Security tests |
| Chat turns were capped by an 18-thread default pool | Load test |
| Per-row queries in "my payments" and the approval queue; slow staff refund list | Profiling |
| The orders page refetched the payment history for every page | Page call counting |

## 5. Not tested, and why

| Item | Reason |
|---|---|
| Real Gemini: classification accuracy, reply quality, embeddings, retrieval quality, latency, cost | No API key |
| Anything on the development database | pgvector needs one administrator install step |
| Python 3.11 and 3.12 | Not installed; sources were only syntax-checked as 3.11 |
| Browsers other than Edge; accessibility | Not available or not attempted |
| Several API workers, TLS, soak or long-duration load | Belongs with deployment |
| Safety, Semgrep | Not installed; Bandit, pip-audit and manual review used instead |

## 6. Remaining risks

The largest is that **no behaviour has been checked against the real model**. After it comes
escalation of unfamiliar wording ([agent report](agent_evaluation.md)). Open security items are
in the [security audit](security_audit.md).
