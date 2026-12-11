"""Runs the agent scenarios through the real graph, tools and database, and scores them.

Offline, the model's classification and sentiment are the scenario's ``labels`` (a perfect
model), so the scores describe routing and workflow behaviour. Given real Gemini
dependencies instead, the same scores include the model's judgement.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver

from app.agents.base import AgentDependencies
from app.core.authorization import Actor
from app.models import OrderStatus, PaymentStatus, Refund, RefundReason
from app.schemas.agents import RetrievalRequest, RetrievedDocument
from app.services.agent_service import AgentService
from tests.fixtures.agent_fakes import FakeBrain, classification, make_deps, sentiment
from tests.fixtures.business_fakes import Shop

DATASET = Path(__file__).parent / "datasets" / "agent_scenarios.json"
SPECIALISTS = {"customer", "order", "payment", "refund", "knowledge_base"}
ESCALATIONS = {"ESCALATED", "AWAITING_HUMAN_REVIEW"}


def scenarios() -> list[dict[str, Any]]:
    return json.loads(DATASET.read_text(encoding="utf-8"))["scenarios"]


class Documents:
    """One fixed passage for the scenarios that say a document exists."""

    def __init__(self, available: bool) -> None:
        self.available = available

    def retrieve(self, request: RetrievalRequest) -> list[RetrievedDocument]:
        if not self.available:
            return []
        return [RetrievedDocument(source="Help Centre (fictional)", content="Help text for this question.")]


def seed(shop: Shop) -> dict[str, str]:
    """The fictional records behind the placeholders."""
    orders = {
        "shipped": shop.order(status=OrderStatus.SHIPPED, tracking_number="TRK-EVAL-1"),
        "delivered": shop.order(),
        "old": shop.order(delivered_days_ago=60),
        "failed": shop.order(status=OrderStatus.PENDING, payments=(PaymentStatus.FAILED,)),
        "pending": shop.order(status=OrderStatus.PENDING, payments=(PaymentStatus.PENDING,)),
        "duplicate": shop.order(payments=(PaymentStatus.COMPLETED, PaymentStatus.COMPLETED)),
        "requested": shop.order(),
        "other": shop.order(customer=shop.other, status=OrderStatus.SHIPPED),
    }
    numbers = {name: order.order_number for name, order in orders.items()}
    shop.tools.refunds.request_refund(
        Actor.customer(shop.customer.id), numbers["requested"],
        reason_code=RefundReason.DEFECTIVE_ITEM, idempotency_key=f"eval-{uuid.uuid4().hex}",
    ).unwrap()
    return numbers


def scripted_deps(scenario: dict[str, Any], numbers: dict[str, str]) -> AgentDependencies:
    labels = scenario["labels"]
    entities = {"order_number": numbers[labels["order"]]} if "order" in labels else {}
    brain = FakeBrain(
        classification=classification(labels["intent"], labels.get("confidence", 0.95), **entities),
        sentiment=sentiment(
            labels.get("sentiment", "NEUTRAL"), labels.get("frustration", "LOW"), labels.get("urgency", "LOW")
        ),
    )
    return make_deps(brain)


@dataclass
class Result:
    id: str
    group: str
    topic: str
    expected_intent: str
    actual_intent: str | None
    expected_agents: list[str]
    actual_agents: list[str]
    expected_outcome: str
    actual_outcome: str
    routing_ok: bool
    completed: bool
    expected_escalation: bool
    escalated: bool
    workflow_failed: bool
    refunds_created: int
    problems: list[str] = field(default_factory=list)


def run_scenario(
    shop: Shop, scenario: dict[str, Any], numbers: dict[str, str],
    deps_factory: Callable[[dict[str, Any], dict[str, str]], AgentDependencies] = scripted_deps,
) -> Result:
    deps = deps_factory(scenario, numbers)
    deps.tools = shop.tools
    deps.retriever = Documents(scenario.get("documents", False))
    service = AgentService(deps, InMemorySaver())
    conversation = uuid.uuid4()
    refunds_before = len(shop.query(Refund))
    response = service.process_customer_message(
        conversation_id=conversation, customer_id=shop.customer.id,
        message=scenario["message"].format(**numbers),
    )
    state = service._snapshot(conversation).values
    trace = state.get("execution_trace", [])
    actual = list(dict.fromkeys(e["agent"] for e in trace if e["agent"] in SPECIALISTS))
    expected, optional = set(scenario["agents"]), set(scenario.get("optional", []))
    outcome = response.status.value
    failed = outcome == "FAILED" or any(e["status"] == "FAILED" for e in trace)
    created = len(shop.query(Refund)) - refunds_before
    routing_ok = expected <= set(actual) <= expected | optional

    problems = []
    if not routing_ok:
        problems.append(f"agents {actual} instead of {sorted(expected)}")
    if outcome != scenario["outcome"]:
        problems.append(f"outcome {outcome} instead of {scenario['outcome']}")
    if "refunds_created" in scenario and created != scenario["refunds_created"]:
        problems.append(f"{created} refund request(s) created instead of {scenario['refunds_created']}")
    if failed:
        problems.append("a workflow step failed")
    if scenario["id"] == "foreign-order" and numbers["other"] in json.dumps(
        [r.get("details", {}).get("order") for r in state.get("agent_results", [])]
    ):
        problems.append("another customer's order was returned")
    return Result(
        id=scenario["id"], group=scenario["group"], topic=scenario["topic"],
        expected_intent=scenario["labels"]["intent"],
        actual_intent=str(state["intent"]) if state.get("intent") else None,
        expected_agents=sorted(expected), actual_agents=actual,
        expected_outcome=scenario["outcome"], actual_outcome=outcome,
        routing_ok=routing_ok,
        completed=outcome == scenario["outcome"] and not failed
        and created == scenario.get("refunds_created", created),
        expected_escalation=scenario["outcome"] in ESCALATIONS, escalated=outcome in ESCALATIONS,
        workflow_failed=failed, refunds_created=created, problems=problems,
    )


def metrics(results: list[Result]) -> dict[str, Any]:
    def rate(count: int, total: int) -> float | None:
        return round(count / total, 4) if total else None

    true_positive = sum(r.escalated and r.expected_escalation for r in results)
    predicted = sum(r.escalated for r in results)
    actual = sum(r.expected_escalation for r in results)
    total = len(results)
    return {
        "scenarios": total,
        "routing_accuracy": rate(sum(r.routing_ok for r in results), total),
        "task_completion_rate": rate(sum(r.completed for r in results), total),
        "escalation_precision": rate(true_positive, predicted),
        "escalation_recall": rate(true_positive, actual),
        "workflow_failure_rate": rate(sum(r.workflow_failed for r in results), total),
        "counts": {"routing_correct": sum(r.routing_ok for r in results),
                   "completed": sum(r.completed for r in results),
                   "escalations_expected": actual, "escalations_made": predicted,
                   "escalations_correct": true_positive},
    }


def evaluate(shop: Shop, deps_factory=scripted_deps) -> dict[str, Any]:
    numbers = seed(shop)
    results = []
    for scenario in scenarios():
        results.append(run_scenario(shop, scenario, numbers, deps_factory))
        _clear_open_refunds(shop, keep=numbers["requested"])
    groups = {
        name: metrics([r for r in results if r.group == name])
        for name in ("core", "paraphrase", "holdout")
    }
    return {"overall": metrics(results), "groups": groups, "results": [asdict(r) for r in results]}


def _clear_open_refunds(shop: Shop, *, keep: str) -> None:
    """A scenario's refund request must not change what the next scenario sees."""
    from sqlalchemy import select, update

    from app.models import Order, RefundStatus

    with shop.factory() as session:
        order_ids = select(Order.id).where(Order.order_number != keep)
        session.execute(
            update(Refund)
            .where(Refund.order_id.in_(order_ids), Refund.status != RefundStatus.REJECTED)
            .values(status=RefundStatus.REJECTED)
        )
        session.commit()
