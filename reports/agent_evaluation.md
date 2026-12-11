# Agent evaluation (Phase 9)

Date: 2026-12-08. Raw results: [data/agent_offline.json](data/agent_offline.json), before this
phase's fixes: [data/agent_offline_before_fixes.json](data/agent_offline_before_fixes.json).

## 1. What was measured

52 fictional scenarios run through the real LangGraph workflow, tools and PostgreSQL. **The
model is simulated**: each scenario supplies the intent and sentiment a correct model would
return. The scores therefore describe routing and workflow behaviour, *not* how well Gemini
classifies. **Intent classification accuracy has not been measured** (no API key).

Dataset: [`agent_scenarios.json`](../backend/tests/evaluation/datasets/agent_scenarios.json), in
three groups:

- **core** (24): common cases.
- **paraphrase** (14): safety and escalation cases worded unlike the keyword rules. The rules
  were then changed using these, so their scores after the fixes are **not** evidence of
  generalisation.
- **holdout** (14): not used to gate or drive changes. It is only partly independent: the same
  author wrote scenarios and rules, and at least one word added by a fix ("qualify") also appears
  in a holdout message.

## 2. Results

| Metric | core (24) | paraphrase (14) | holdout (14) | all (52) |
|---|---|---|---|---|
| Routing accuracy | 100% (24/24) | 100% (14/14) | **57.1% (8/14)** | 88.5% (46/52) |
| Task completion | 100% (24/24) | 100% (14/14) | **71.4% (10/14)** | 92.3% (48/52) |
| Escalation precision | 100% (8/8) | 100% (12/12) | 100% (5/5) | 100% (25/25) |
| Escalation recall | 100% (8/8) | 100% (12/12) | **55.6% (5/9)** | 86.2% (25/29) |
| Workflow failure rate | 0% | 0% | 0% | 0% |

Before the fixes:

| Metric | core | paraphrase | holdout | all |
|---|---|---|---|---|
| Routing accuracy | 100% | 42.9% | 50.0% | 71.2% |
| Task completion | 91.7% | 50.0% | 64.3% | 73.1% |
| Escalation precision | 88.9% | 85.7% | 83.3% | 86.4% |
| Escalation recall | 100% | 50.0% | 55.6% | 65.5% |

**Holdout escalation recall did not change.** The keyword fixes solved the cases they were
written for and did not generalise to new wording.

## 3. Holdout failures (open)

| Message | What happened | Wanted |
|---|---|---|
| "Put me through to a supervisor please." | Answered from documents | A person |
| "Is it possible to get an actual person to help me?" | Answered from documents | A person |
| "I will be contacting my attorney." | Answered from documents | A person |
| "There is a transaction on my card from your store that is not mine." | Asked a clarifying question | A person |
| "My child got hurt…", "The speaker overheated…" | Escalated, but searched documents first | Escalate at once |

## 4. Fixed in this phase

- A refund **eligibility question** now only checks the rules; before, it opened a refund request.
- "I want a refund." without an order now asks which order.
- Wider keyword rules for safety, legal, account-security, payment-dispute and human requests.
- An urgent product complaint now escalates even when a help article was found.
- A crash in the review step no longer contradicts the stored staff decision.
- After a provider outage, later agents do not call the model again in the same turn.

## 5. Per-agent verification

All agents (classification, sentiment, supervisor, customer, order, payment, refund, knowledge
base, response generation, human escalation) have tests in `backend/tests/agents/`, together with
conditional routing, state reset between turns, loop and recursion limits, crash containment,
conversation continuity, PostgreSQL checkpoint persistence across restarts, interrupt and resume,
and both approval and rejection. A normal turn makes three model calls (classification,
sentiment, reply).

## 6. Remaining risks and recommendation

Routing safeguards are **English keyword rules**. A customer asking for a person, or reporting a
legal, safety or fraud concern in other words or another language, may get an automated answer.

Recommended, in this order:

1. Run the live evaluation (`python scripts/check.py live`) to see what Gemini itself reports.
2. Let the model's signals add caution: for example, a "wants a person / legal / fraud" field in
   the classification, or honouring the sentiment model's escalation recommendation on its own.
   This changes the Phase 4 design rule "sentiment alone never escalates", so it needs your
   decision, and a measurement of how much it over-escalates.
3. Have someone other than the rule author write a new holdout set.
