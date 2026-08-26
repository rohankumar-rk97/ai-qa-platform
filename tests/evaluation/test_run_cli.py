"""Smoke test for evaluation CLI."""

from __future__ import annotations

from pathlib import Path

from evaluation.run import main


def test_evaluation_run_writes_report(tmp_path: Path, monkeypatch) -> None:
    import evaluation.run as run_mod

    reports = tmp_path / "reports"
    monkeypatch.setattr(run_mod, "REPORTS", reports)
    assert main() == 0
    assert (reports / "latest.json").exists()
    files = list(reports.glob("evaluation-*.json"))
    assert files
