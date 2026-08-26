# Evaluation

Measurable quality is mandatory. Offline datasets live under `evaluation/`.

```text
evaluation/
├── datasets/
│   ├── requirements/
│   ├── test_cases/
│   └── automation/
├── evaluators/
│   ├── requirement_evaluator.py
│   ├── testcase_evaluator.py
│   └── automation_evaluator.py
└── reports/          # generated; gitignored except .gitkeep
```

## Metrics

| Area | Metrics |
| --- | --- |
| Requirement | Accuracy, completeness, hallucination rate |
| Test cases | Requirement/negative/boundary coverage, duplication, priority accuracy |
| Automation | Compile, execution, framework compliance, reuse, correctness |

## Run

```bash
make evaluate
# or
uv run python -m evaluation.run
```

Reports write to `evaluation/reports/` as versioned JSON.
