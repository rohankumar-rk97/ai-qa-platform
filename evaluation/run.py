"""CLI entrypoint: `python -m evaluation.run`."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from evaluation.evaluators.automation_evaluator import evaluate_automation_dataset
from evaluation.evaluators.requirement_evaluator import evaluate_requirement_dataset
from evaluation.evaluators.testcase_evaluator import evaluate_testcase_dataset

ROOT = Path(__file__).resolve().parent
DATASETS = ROOT / "datasets"
REPORTS = ROOT / "reports"


def main() -> int:
    REPORTS.mkdir(parents=True, exist_ok=True)
    report = {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(UTC).isoformat(),
        "results": {
            "requirements": evaluate_requirement_dataset(DATASETS / "requirements"),
            "test_cases": evaluate_testcase_dataset(DATASETS / "test_cases"),
            "automation": evaluate_automation_dataset(DATASETS / "automation"),
        },
    }
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = REPORTS / f"evaluation-{stamp}.json"
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    latest = REPORTS / "latest.json"
    latest.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {out}")
    print(f"Wrote {latest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
