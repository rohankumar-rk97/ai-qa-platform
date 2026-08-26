"""Requirement faithfulness / completeness / hallucination metrics."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _tokenize(text: str) -> set[str]:
    return {t.lower() for t in text.replace(",", " ").split() if len(t) > 2}


def evaluate_requirement_case(case: dict[str, Any]) -> dict[str, Any]:
    expected = case["expected"]
    predicted = case["predicted"]
    expected_ac = {item["text"].strip().lower() for item in expected.get("acceptance_criteria", [])}
    predicted_ac = {
        item["text"].strip().lower()
        for item in predicted.get("acceptance_criteria", [])
    }
    true_pos = len(expected_ac & predicted_ac)
    precision = true_pos / len(predicted_ac) if predicted_ac else 0.0
    recall = true_pos / len(expected_ac) if expected_ac else 1.0
    invented = predicted_ac - expected_ac
    # Hallucination: predicted AC tokens not grounded in ticket text
    ticket_tokens = _tokenize(case.get("ticket_text", ""))
    hallucinated = 0
    for ac in predicted_ac:
        if not (_tokenize(ac) & ticket_tokens) and ac not in expected_ac:
            hallucinated += 1
    hallucination_rate = hallucinated / len(predicted_ac) if predicted_ac else 0.0
    return {
        "id": case["id"],
        "accuracy": round(precision, 4),
        "completeness": round(recall, 4),
        "hallucination_rate": round(hallucination_rate, 4),
        "invented_count": len(invented),
    }


def evaluate_requirement_dataset(path: Path) -> dict[str, Any]:
    cases = []
    for file in sorted(path.glob("*.json")):
        if file.name.startswith("_"):
            continue
        cases.append(evaluate_requirement_case(json.loads(file.read_text(encoding="utf-8"))))
    if not cases:
        return {"cases": [], "summary": {}}
    n = len(cases)
    summary = {
        "count": n,
        "accuracy": round(sum(c["accuracy"] for c in cases) / n, 4),
        "completeness": round(sum(c["completeness"] for c in cases) / n, 4),
        "hallucination_rate": round(sum(c["hallucination_rate"] for c in cases) / n, 4),
    }
    return {"cases": cases, "summary": summary}
