"""Product knowledge packs: curated domain truth loaded from config/knowledge."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field


class KnowledgePackModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


class StandingInvariant(KnowledgePackModel):
    id: str
    text: str
    severity: str = "must_cover"
    action_owner: str = "qa"
    applies_when: str = "always"


class ProductKnowledge(KnowledgePackModel):
    """Minimal pack surface used by retrieval fallback and doctor.

    Accepts TBO pack field ``standing_coverage`` (and optional legacy
    ``standing_invariants``).
    """

    product: str
    version: str = "v1"
    standing_coverage: list[StandingInvariant] = Field(default_factory=list)
    standing_invariants: list[StandingInvariant] = Field(default_factory=list)
    raw: dict[str, Any] = Field(default_factory=dict)
    narrative: str = ""

    @property
    def invariants(self) -> list[StandingInvariant]:
        return self.standing_coverage or self.standing_invariants

    def as_prompt_text(self, *, max_chars: int = 20_000) -> str:
        lines = [f"# Product knowledge: {self.product} ({self.version})", ""]
        if self.invariants:
            lines.append("## Standing coverage")
            for item in self.invariants:
                lines.append(f"- [{item.severity}] {item.id}: {item.text}")
            lines.append("")
        if self.narrative.strip():
            lines.append("## Narrative")
            lines.append(self.narrative.strip())
            lines.append("")
        skip = {
            "product",
            "version",
            "standing_coverage",
            "standing_invariants",
        }
        remainder = {key: value for key, value in self.raw.items() if key not in skip}
        if remainder:
            lines.append("## Structured facts")
            lines.append(yaml.safe_dump(remainder, sort_keys=False).strip())
        text = "\n".join(lines).strip()
        if len(text) > max_chars:
            return text[: max_chars - 20] + "\n…[truncated]"
        return text


def load_product_knowledge(root: Path, product: str) -> ProductKnowledge | None:
    """Load `<product>.yaml` (+ optional `.md`) from the knowledge root."""
    key = product.strip()
    if not key or key.startswith("REPLACE_WITH_"):
        return None
    yaml_path = root / f"{key}.yaml"
    if not yaml_path.is_file():
        return None
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return None
    narrative_path = root / f"{key}.md"
    narrative = (
        narrative_path.read_text(encoding="utf-8") if narrative_path.is_file() else ""
    )
    pack = ProductKnowledge.model_validate(
        {
            **raw,
            "product": raw.get("product") or key,
            "raw": raw,
            "narrative": narrative,
        }
    )
    return pack


def list_knowledge_products(root: Path) -> list[str]:
    if not root.is_dir():
        return []
    return sorted(
        path.stem
        for path in root.glob("*.yaml")
        if path.is_file() and not path.stem.endswith(".bootstrap")
    )
