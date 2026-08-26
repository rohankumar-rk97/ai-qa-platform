"""Automation compile / execution / framework / reuse metrics."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def evaluate_automation_case(case: dict[str, Any]) -> dict[str, Any]:
    expected = case["expected"]
    predicted = case["predicted"]
    compile_ok = bool(predicted.get("compile_passed"))
    exec_ok = bool(predicted.get("tests_passed"))
    framework_ok = predicted.get("framework") == expected.get("framework")
    expected_reuse = set(expected.get("reusable_components", []))
    predicted_reuse = set(predicted.get("reusable_components", []))
    reuse = (
        len(expected_reuse & predicted_reuse) / len(expected_reuse) if expected_reuse else 1.0
    )
    expected_files = set(expected.get("files_to_create", [])) | set(
        expected.get("files_to_modify", [])
    )
    predicted_files = set(predicted.get("files_to_create", [])) | set(
        predicted.get("files_to_modify", [])
    )
    correctness = (
        len(expected_files & predicted_files) / len(expected_files) if expected_files else 1.0
    )
    return {
        "id": case["id"],
        "compilation": 1.0 if compile_ok else 0.0,
        "test_execution": 1.0 if exec_ok else 0.0,
        "framework_compliance": 1.0 if framework_ok else 0.0,
        "reuse": round(reuse, 4),
        "correctness": round(correctness, 4),
    }


def evaluate_automation_dataset(path: Path) -> dict[str, Any]:
    cases = []
    for file in sorted(path.glob("*.json")):
        if file.name.startswith("_"):
            continue
        cases.append(evaluate_automation_case(json.loads(file.read_text(encoding="utf-8"))))
    if not cases:
        return {"cases": [], "summary": {}}
    n = len(cases)
    keys = ["compilation", "test_execution", "framework_compliance", "reuse", "correctness"]
    summary = {"count": n, **{k: round(sum(c[k] for c in cases) / n, 4) for k in keys}}
    return {"cases": cases, "summary": summary}
