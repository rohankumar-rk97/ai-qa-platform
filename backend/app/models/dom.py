"""DOM snapshot models for Playwright MCP integration in Phase 2.

The inspect_dom node navigates target pages via Playwright MCP, captures
accessibility trees and element metadata, then stores the results as
DOMSnapshot objects. These feed into the generate_automation node so that
the LLM produces code with real selectors rather than hallucinated ones.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field

from backend.app.models.common import StrictModel


class ElementInfo(StrictModel):
    """A single interactable element discovered via Playwright MCP snapshot."""

    role: str
    """Accessibility role (button, textbox, link, heading, etc.)."""

    name: str
    """Accessible name as reported by the accessibility tree."""

    selector_primary: str
    """Best available selector ([data-testid] preferred)."""

    selector_fallbacks: list[str] = Field(default_factory=list)
    """Alternative selectors in descending stability order."""

    confidence: float = Field(ge=0.0, le=1.0)
    """Stability confidence score based on selector type hierarchy."""

    visible: bool = True
    enabled: bool = True
    bounding_box: dict[str, float] | None = None
    """Optional {x, y, width, height} for spatial context."""


class FormInfo(StrictModel):
    """A detected form structure on the page."""

    name: str | None = None
    action: str | None = None
    method: str | None = None
    fields: list[str] = Field(default_factory=list)
    """Accessible names or labels of the form's input elements."""


class NavigationLink(StrictModel):
    """A navigation link discovered on the page."""

    text: str
    href: str
    role: str = "link"


class DOMSnapshot(StrictModel):
    """DOM inspection result for a single page or application state.

    Produced by the inspect_dom node in the Phase 2 automation workflow
    using Playwright MCP's navigate + snapshot capabilities.
    """

    url: str
    page_title: str
    timestamp: datetime
    elements: list[ElementInfo] = Field(default_factory=list)
    accessibility_tree_summary: str = ""
    """Condensed accessibility tree for LLM context window efficiency."""

    forms: list[FormInfo] = Field(default_factory=list)
    """Form structures detected on the page."""

    navigation_links: list[NavigationLink] = Field(default_factory=list)
    """Navigation items for multi-page flow awareness."""
