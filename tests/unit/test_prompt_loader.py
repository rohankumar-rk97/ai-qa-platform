from pathlib import Path

import pytest
from backend.app.prompts.loader import PromptError, PromptLoader


def test_loads_and_renders_versioned_prompt(tmp_path: Path) -> None:
    prompt_dir = tmp_path / "example"
    prompt_dir.mkdir()
    (prompt_dir / "v2.yaml").write_text(
        "name: example\nversion: v2\nsystem: 'System {topic}'\nuser: 'User {value}'\n",
        encoding="utf-8",
    )

    loader = PromptLoader(tmp_path)
    template = loader.load("example", "v2")

    assert template.render(topic="QA", value=3) == ("System QA", "User 3")
    assert loader.load("example", "v2") is template


def test_rejects_missing_prompt_value(tmp_path: Path) -> None:
    prompt_dir = tmp_path / "example"
    prompt_dir.mkdir()
    (prompt_dir / "v1.yaml").write_text(
        "name: example\nversion: v1\nsystem: '{required}'\nuser: test\n",
        encoding="utf-8",
    )

    with pytest.raises(PromptError, match="required"):
        PromptLoader(tmp_path).load("example").render()


def test_renders_list_of_models_with_str_enums(tmp_path: Path) -> None:
    from backend.app.models.common import TestType
    from backend.app.models.testcase import TestScenario

    prompt_dir = tmp_path / "example"
    prompt_dir.mkdir()
    (prompt_dir / "v1.yaml").write_text(
        "name: example\nversion: v1\nsystem: sys\nuser: '{scenarios}'\n",
        encoding="utf-8",
    )
    scenarios = [
        TestScenario(
            id="S1",
            title="Happy path",
            description="desc",
            requirement_ids=["R1"],
            test_type=TestType.FUNCTIONAL,
            rationale="covers AC",
        )
    ]

    _, user = PromptLoader(tmp_path).load("example").render(scenarios=scenarios)

    assert "Happy path" in user
    assert "functional" in user


def test_test_cases_prompt_renders_scenario_models() -> None:
    """generate_test_cases feeds a list[TestScenario] straight into the prompt."""
    from backend.app.models.common import TestType
    from backend.app.models.requirement import AcceptanceCriterion, Requirement
    from backend.app.models.testcase import TestScenario

    requirement = Requirement(
        id="R1",
        ticket_id="163207",
        summary="Itinerary PDF omits products",
        description="PDF shows fewer products than the trip details page.",
        acceptance_criteria=[
            AcceptanceCriterion(id="AC1", text="PDF includes confirmed items", source="ticket")
        ],
    )
    scenarios = [
        TestScenario(
            id="S1",
            title="Confirmed items appear in PDF",
            description="All confirmed items are present",
            requirement_ids=["R1"],
            test_type=TestType.REGRESSION,
            rationale="Covers AC1",
        )
    ]

    _, user = (
        PromptLoader()
        .load("test_cases")
        .render(requirement=requirement, scenarios=scenarios, feedback=["tighten oracles"])
    )

    assert "Confirmed items appear in PDF" in user
    assert "regression" in user
    assert "tighten oracles" in user
