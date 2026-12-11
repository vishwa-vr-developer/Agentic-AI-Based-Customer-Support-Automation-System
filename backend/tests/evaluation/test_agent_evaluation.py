"""Agent evaluation: routing, escalation and completion over the scenario dataset.

Offline run (deterministic, no key): the model's labels come from the dataset, so the
numbers describe the agents given correct classification, not classification accuracy.
The live run measures both.

Set EVAL_OUTPUT_DIR to also write the full results as JSON.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from app.agents.base import AgentDependencies
from app.core.gemini_config import get_gemini_settings
from tests.evaluation import agent_eval


def _save(name: str, report: dict[str, Any]) -> None:
    if directory := os.environ.get("EVAL_OUTPUT_DIR"):
        Path(directory).mkdir(parents=True, exist_ok=True)
        Path(directory, name).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def _summary(report: dict[str, Any], groups: tuple[str, ...]) -> list[str]:
    return [
        f"{r['id']}: {'; '.join(r['problems'])}"
        for r in report["results"]
        if r["group"] in groups and r["problems"]
    ]


def test_dataset_is_well_formed() -> None:
    cases = agent_eval.scenarios()
    assert len({c["id"] for c in cases}) == len(cases)
    assert {c["group"] for c in cases} == {"core", "paraphrase", "holdout"}
    for case in cases:
        assert set(case["agents"]) <= agent_eval.SPECIALISTS, case["id"]


def test_offline_agent_evaluation(shop) -> None:
    report = agent_eval.evaluate(shop)
    _save("agent_offline.json", report)

    # The development groups must all pass. The holdout group is only reported: gating
    # on it would turn it into something the rules get tuned against.
    assert _summary(report, ("core", "paraphrase")) == []
    assert report["overall"]["workflow_failure_rate"] == 0


@pytest.mark.live
def test_live_agent_evaluation(shop) -> None:
    """Real Gemini classification, sentiment and replies. Costs quota: several calls per case."""
    key = get_gemini_settings().gemini_api_key
    if not (key and key.get_secret_value().strip()):
        pytest.skip("GEMINI_API_KEY is not configured: no live call was made")

    report = agent_eval.evaluate(shop, lambda scenario, numbers: AgentDependencies.create())
    results = report["results"]
    report["overall"]["intent_accuracy"] = round(
        sum(r["actual_intent"] == r["expected_intent"] for r in results) / len(results), 4
    )
    _save("agent_live.json", report)

    assert report["overall"]["workflow_failure_rate"] <= 0.1, _summary(report, ("core",))
