# Performance report (Phase 9)

Date: 2026-12-08. Intel Core Ultra 5 225H (14 logical processors), 15.4 GB RAM, Windows 11,
PostgreSQL 18 and one API process on the same machine.

**Gemini is replaced by a stand-in everywhere here**: nothing was sent to Google and no model
latency or cost was measured. With the real model, chat time will be dominated by Gemini.

**Absolute timings on this laptop vary by about a factor of two.** Compare numbers only within
one table.

## 1. Test data

A separate database (`*_perf`, built by `scripts/load_test.py seed`): 100,000 orders and
payments, 200,000 order items and messages, 30,000 tickets, 20,000 conversations, 10,000
refunds and knowledge passages, 5,010 users.

## 2. Database optimisations

Profiled before changing anything ([before](data/profile_before.txt),
[after](data/profile_after.txt), same conditions):

| Request | Before | After | Change made |
|---|---|---|---|
| Staff refund list | 4 queries, 153 ms | 6 queries, 86 ms | Load related rows for the page only, instead of joining whole tables before sorting |
| My payments (100) | 25 queries, 54 ms | 4 queries, 31 ms | Audit rows inserted in one statement |
| Pending approvals (50) | 54 queries, 61 ms | 5 queries, 33 ms | Tickets loaded in one query |
| Refund by number | Sequential scan, 6.9 ms SQL | Index, 1.8 ms SQL | `upper(...)` indexes on order, payment, refund and ticket numbers (migration `e5b9a2d7c4f1`) |

A [later profile](data/profile_final.txt) of the finished code shows the same query counts, with
slower timings from machine variation. Tests in `backend/tests/performance/` keep the query
counts flat and the indexes usable.

Not changed: the staff ticket, refund and conversation lists still scan their table to sort it
(about 8 to 50 ms at this size). Composite sort indexes would help if these grow much larger.
Connection pool settings were left at their defaults; no pool timeout occurred under load.

## 3. Load test

20 concurrent users, 30 seconds per scenario, no think time, rate limits off
([data](data/load_20_users.json)):

| Scenario | Requests/s | Average | Median | P95 | P99 | Errors |
|---|---|---|---|---|---|---|
| Chat | 8.4 | 2356 ms | 2343 ms | 2868 ms | 2947 ms | 0% |
| Customer dashboard | 59.4 | 333 ms | 306 ms | 566 ms | 715 ms | 0% |
| Conversation history | 76.1 | 258 ms | 224 ms | 431 ms | 602 ms | 0% |
| Order lookup | 68.4 | 286 ms | 262 ms | 441 ms | 515 ms | 0% |
| Ticket retrieval | 71.3 | 278 ms | 247 ms | 450 ms | 694 ms | 0% |
| Knowledge search | 62.4 | 314 ms | 285 ms | 478 ms | 603 ms | 0% |
| Staff queues | 45.0 | 438 ms | 406 ms | 684 ms | 932 ms | 0% |

Server CPU was 93% to 125% of one core and memory at most 221 MB. This run was made on battery.
An [earlier run](data/load_20_users_earlier_run.json) the same day was about twice as fast
(chat 15.4 requests/s, order lookup 119/s).

**The limit is CPU in a single Python process.** More throughput needs more worker processes,
which first needs shared rate limiting and conversation locking (Phase 10).

## 4. Chat concurrency

Chat turns ran on the event loop's default pool: 18 threads on this machine. A turn mostly waits
for the model, so that capped chat well below the CPU limit. They now run on their own pool
(`CHAT_MAX_CONCURRENCY`, default 40). Compared alternately under the same conditions
([data](data/load_chat_pool_comparison.json)):

| Case | Run | 18 threads | 40 threads |
|---|---|---|---|
| Model delay 1 s per call, 60 users | 1 | 5.6 requests/s, median 9.5 s | 9.1 requests/s, median 5.9 s |
| | 2 | 5.6 requests/s, median 9.7 s | 7.9 requests/s, median 6.4 s |
| No model delay, 20 users | 1 | 8.2 requests/s | 14.6 requests/s |
| | 2 | 8.2 requests/s | 8.9 requests/s |

The gain with a slow model is consistent. With no delay the result is dominated by machine
variation; no regression was seen.

LangGraph's `PostgresSaver` also allows only one checkpoint operation at a time per process. It
was not changed.

## 5. AI call efficiency

| Item | Result |
|---|---|
| Model calls per normal chat turn | 3 (classification, sentiment, reply) |
| Embedding calls per knowledge question | 1 |
| Model attempts during an outage | 4 per turn, previously 12 |
| Retrieval, 32 chunks, no network | median 8 ms ([RAG report](rag_evaluation.md)) |

Classification and sentiment could run in parallel or be merged into one call. This was not done:
it changes the Phase 4 graph, and the benefit depends on real model latency, which is unmeasured.

## 6. Frontend

| Change | Effect |
|---|---|
| HTTP client reuses one TLS context | Client setup 16 ms → 0.15 ms per API call |
| Orders page caches the payment history separately | Turning a page no longer refetches it (up to 5 requests) |

Pages make 1 to 9 API calls on first load and none on a rerun within 30 seconds (tested).

## 7. Not measured

Real Gemini and embedding latency; several workers; network latency between components;
long-duration load; browser rendering time.
