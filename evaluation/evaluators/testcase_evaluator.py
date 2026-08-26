"""Test case coverage / quality / duplication / priority metrics."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def evaluate_testcase_case(case: dict[str, Any]) -> dict[str, Any]:
    expected = case["expected"]
    predicted = case["predicted"]
    req_ids = set(expected.get("requirement_ids", []))
    covered = set()
    titles: list[str] = []
    priority_hits = 0
    priority_total = 0
    negative = 0
    boundary = 0
    for tc in predicted.get("test_cases", []):
        covered.update(tc.get("requirement_ids", []))
        titles.append(tc.get("title", "").strip().lower())
        if tc.get("test_type") == "negative":
            negative += 1
        if tc.get("test_type") == "boundary":
            boundary += 1
        exp_priority = expected.get("priorities", {}).get(tc.get("id"))
        if exp_priority is not None:
            priority_total += 1
            if tc.get("priority") == exp_priority:
                priority_hits += 1
    dup = len(titles) - len(set(titles))
    req_coverage = len(covered & req_ids) / len(req_ids) if req_ids else 1.0
    return {
        "id": case["id"],
        "requirement_coverage": round(req_coverage, 4),
        "negative_coverage": 1.0 if negative > 0 else 0.0,
        "boundary_coverage": 1.0 if boundary > 0 else 0.0,
        "duplication_rate": round(dup / len(titles), 4) if titles else 0.0,
        "priority_accuracy": round(priority_hits / priority_total, 4) if priority_total else 1.0,
    }


def evaluate_testcase_dataset(path: Path) -> dict[str, Any]:
    cases = []
    for file in sorted(path.glob("*.json")):
        if file.name.startswith("_"):
            continue
        cases.append(evaluate_testcase_case(json.loads(file.read_text(encoding="utf-8"))))
    if not cases:
        return {"cases": [], "summary": {}}
    n = len(cases)
    keys = [
        "requirement_coverage",
        "negative_coverage",
        "boundary_coverage",
        "duplication_rate",
        "priority_accuracy",
    ]
    summary = {"count": n, **{k: round(sum(c[k] for c in cases) / n, 4) for k in keys}}
    return {"cases": cases, "summary": summary}
