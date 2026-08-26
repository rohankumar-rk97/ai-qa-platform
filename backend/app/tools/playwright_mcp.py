"""Playwright MCP tool for DOM inspection.

Wraps Playwright MCP server calls (navigate, snapshot) to provide real
DOM selectors for test automation code generation. This tool handles
external I/O only — no business logic, no LLM reasoning.

Selector confidence is scored by type hierarchy:
  data-testid: 0.95 (purpose-built, very stable)
  id:          0.80 (stable but can change in refactors)
  aria-label:  0.75 (accessibility, fairly stable)
  role+name:   0.70 (semantic, may change with text)
  css class:   0.30 (utility classes change often)
  xpath:       0.10 (extremely fragile)
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime
from logging import getLogger
from typing import Any

from backend.app.models.dom import DOMSnapshot, ElementInfo, FormInfo, NavigationLink

_log = getLogger(__name__)

# Selector confidence by type — higher is more stable across releases.
_SELECTOR_CONFIDENCE: dict[str, float] = {
    "data-testid": 0.95,
    "id": 0.80,
    "aria-label": 0.75,
    "role-name": 0.70,
    "css-class": 0.30,
    "xpath": 0.10,
}

# Timeout for individual MCP operations.
_MCP_TIMEOUT_SECONDS = 30


class PlaywrightMCPError(RuntimeError):
    """Raised when the Playwright MCP server call fails."""


class PlaywrightMCPTool:
    """Wraps Playwright MCP subprocess calls for navigate + snapshot.

    The tool launches the MCP server as a subprocess using stdio transport,
    sends JSON-RPC requests, and parses responses. The server lifecycle is
    managed per-inspection session (one set of pages).

    This tool does NOT interpret the DOM semantically — it extracts raw
    element data and scores selectors by stability. The workflow node
    decides which pages to inspect and how to use the results.
    """

    def __init__(
        self,
        *,
        command: str = "npx",
        args: tuple[str, ...] = ("@playwright/mcp@latest",),
        timeout_seconds: float = _MCP_TIMEOUT_SECONDS,
    ) -> None:
        self._command = command
        self._args = args
        self._timeout = timeout_seconds
        self._process: asyncio.subprocess.Process | None = None
        self._request_id = 0

    # ──────────────────────────────────────────────────────────────────────
    # Lifecycle
    # ──────────────────────────────────────────────────────────────────────

    async def start(self) -> None:
        """Start the Playwright MCP subprocess."""
        if self._process is not None:
            return
        self._process = await asyncio.create_subprocess_exec(
            self._command,
            *self._args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        # Send initialize request per MCP protocol
        await self._send_request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "ai-qa-platform", "version": "1.0.0"},
        })

    async def stop(self) -> None:
        """Terminate the MCP subprocess cleanly."""
        if self._process is None:
            return
        try:
            if self._process.stdin:
                self._process.stdin.close()
            self._process.terminate()
            await asyncio.wait_for(self._process.wait(), timeout=5.0)
        except (TimeoutError, ProcessLookupError):
            self._process.kill()
        finally:
            self._process = None

    async def __aenter__(self) -> PlaywrightMCPTool:
        await self.start()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.stop()

    # ──────────────────────────────────────────────────────────────────────
    # Public API
    # ──────────────────────────────────────────────────────────────────────

    async def navigate(self, url: str) -> dict[str, Any]:
        """Navigate to a URL and return the page metadata."""
        result = await self._call_tool("browser_navigate", {"url": url})
        return result

    async def snapshot(self) -> dict[str, Any]:
        """Take an accessibility snapshot of the current page."""
        result = await self._call_tool("browser_snapshot", {})
        return result

    async def inspect_page(self, url: str) -> DOMSnapshot:
        """Navigate to a URL, snapshot the DOM, and return a structured DOMSnapshot.

        This is the primary method used by the workflow service layer.
        It composes navigate + snapshot into a single DOMSnapshot with
        scored selectors.
        """
        nav_result = await self.navigate(url)
        snapshot_result = await self.snapshot()

        page_title = _extract_page_title(nav_result)
        elements = _extract_elements(snapshot_result)
        forms = _extract_forms(snapshot_result)
        nav_links = _extract_navigation_links(snapshot_result)
        tree_summary = _build_tree_summary(snapshot_result)

        return DOMSnapshot(
            url=url,
            page_title=page_title,
            timestamp=datetime.now(UTC),
            elements=elements,
            accessibility_tree_summary=tree_summary,
            forms=forms,
            navigation_links=nav_links,
        )

    # ──────────────────────────────────────────────────────────────────────
    # MCP Protocol (stdio JSON-RPC)
    # ──────────────────────────────────────────────────────────────────────

    async def _call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Call an MCP tool and return the parsed result."""
        response = await self._send_request("tools/call", {
            "name": tool_name,
            "arguments": arguments,
        })
        # MCP tool responses have a "content" array; extract text content.
        content = response.get("content", [])
        if not content:
            return {}
        # Merge all text content blocks.
        text_parts = [
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        merged = "\n".join(text_parts)
        # Try to parse as JSON; some tools return structured data in text.
        try:
            return json.loads(merged) if merged.strip().startswith("{") else {"raw": merged}
        except json.JSONDecodeError:
            return {"raw": merged}

    async def _send_request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Send a JSON-RPC request over stdio and read the response."""
        if self._process is None or self._process.stdin is None or self._process.stdout is None:
            raise PlaywrightMCPError("MCP process not started")

        self._request_id += 1
        request = {
            "jsonrpc": "2.0",
            "id": self._request_id,
            "method": method,
            "params": params,
        }
        payload = json.dumps(request)
        # MCP stdio uses Content-Length header framing.
        message = f"Content-Length: {len(payload)}\r\n\r\n{payload}"
        self._process.stdin.write(message.encode())
        await self._process.stdin.drain()

        try:
            response_data = await asyncio.wait_for(
                self._read_response(), timeout=self._timeout
            )
        except TimeoutError as exc:
            raise PlaywrightMCPError(
                f"MCP call {method} timed out after {self._timeout}s"
            ) from exc

        if "error" in response_data:
            error = response_data["error"]
            raise PlaywrightMCPError(
                f"MCP error {error.get('code', 'unknown')}: {error.get('message', '')}"
            )
        return response_data.get("result", {})

    async def _read_response(self) -> dict[str, Any]:
        """Read a JSON-RPC response from stdout using Content-Length framing."""
        assert self._process is not None and self._process.stdout is not None

        # Read headers until empty line.
        content_length = 0
        while True:
            line = await self._process.stdout.readline()
            if not line or line == b"\r\n" or line == b"\n":
                break
            header = line.decode("utf-8").strip()
            if header.lower().startswith("content-length:"):
                content_length = int(header.split(":", 1)[1].strip())

        if content_length == 0:
            raise PlaywrightMCPError("No Content-Length in MCP response")

        body = await self._process.stdout.readexactly(content_length)
        return json.loads(body.decode("utf-8"))


# ──────────────────────────────────────────────────────────────────────────────
# Extraction helpers (pure functions, no I/O)
# ──────────────────────────────────────────────────────────────────────────────


def _extract_page_title(nav_result: dict[str, Any]) -> str:
    """Extract page title from navigation result."""
    if "raw" in nav_result:
        # Parse title from the text response.
        text = nav_result["raw"]
        for line in text.splitlines():
            if "title:" in line.lower():
                return line.split(":", 1)[1].strip()
    return nav_result.get("title", "Unknown Page")


def _extract_elements(snapshot_result: dict[str, Any]) -> list[ElementInfo]:
    """Parse the accessibility tree snapshot into scored ElementInfo objects."""
    elements: list[ElementInfo] = []

    raw = snapshot_result.get("raw", "")
    if not raw:
        return elements

    # Parse the accessibility tree text format.
    # Playwright MCP returns lines like: "- role name [ref=N]"
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("-"):
            continue

        element = _parse_element_line(line)
        if element is not None:
            elements.append(element)

    return elements


def _parse_element_line(line: str) -> ElementInfo | None:
    """Parse a single accessibility tree line into an ElementInfo."""
    # Pattern: "- role "name" [ref=N]" or "- role name"
    # Strip leading dash/whitespace.
    content = line.lstrip("- ").strip()
    if not content:
        return None

    # Extract role (first word).
    parts = content.split(None, 1)
    if not parts:
        return None

    role = parts[0].lower()
    remainder = parts[1] if len(parts) > 1 else ""

    # Skip non-interactive elements for selector extraction.
    interactive_roles = {
        "button", "textbox", "link", "checkbox", "radio", "combobox",
        "menuitem", "tab", "switch", "slider", "spinbutton", "searchbox",
        "option", "listbox", "menu", "menubar", "navigation", "dialog",
    }
    if role not in interactive_roles:
        return None

    # Extract name (quoted or unquoted).
    name = ""
    name_match = re.search(r'"([^"]*)"', remainder)
    if name_match:
        name = name_match.group(1)
    else:
        # Use remainder before any brackets as name.
        name = re.sub(r"\[.*?\]", "", remainder).strip()

    if not name:
        return None

    # Build selectors in stability order.
    primary, fallbacks, confidence = _build_selectors(role, name)

    return ElementInfo(
        role=role,
        name=name,
        selector_primary=primary,
        selector_fallbacks=fallbacks,
        confidence=confidence,
        visible=True,
        enabled=True,
    )


def _build_selectors(role: str, name: str) -> tuple[str, list[str], float]:
    """Build selectors in priority order and return (primary, fallbacks, confidence).

    Priority: data-testid > id > aria-label > role[name] > css class
    Since we're working from the accessibility tree, we generate
    role-based and aria-based selectors. data-testid selectors would
    come from the full DOM if available.
    """
    selectors: list[tuple[str, float]] = []

    # Aria-label selector (common for buttons and links).
    if name:
        aria_selector = f'[aria-label="{name}"]'
        selectors.append((aria_selector, _SELECTOR_CONFIDENCE["aria-label"]))

    # Role + name selector (Playwright's preferred locator).
    role_selector = f'role={role}[name="{name}"]'
    selectors.append((role_selector, _SELECTOR_CONFIDENCE["role-name"]))

    # Playwright getByRole equivalent.
    get_by_role = f'page.get_by_role("{role}", name="{name}")'
    selectors.append((get_by_role, _SELECTOR_CONFIDENCE["role-name"]))

    if not selectors:
        return f'role={role}[name="{name}"]', [], _SELECTOR_CONFIDENCE["xpath"]

    # Primary is highest confidence.
    selectors.sort(key=lambda item: item[1], reverse=True)
    primary = selectors[0][0]
    fallbacks = [selector for selector, _ in selectors[1:]]
    confidence = selectors[0][1]

    return primary, fallbacks, confidence


def _extract_forms(snapshot_result: dict[str, Any]) -> list[FormInfo]:
    """Extract form structures from the snapshot."""
    forms: list[FormInfo] = []
    raw = snapshot_result.get("raw", "")
    if not raw:
        return forms

    # Look for form-like groupings in the tree.
    current_form_fields: list[str] = []
    in_form = False

    for line in raw.splitlines():
        stripped = line.strip()
        if "form" in stripped.lower() and stripped.startswith("-"):
            if in_form and current_form_fields:
                forms.append(FormInfo(fields=current_form_fields))
            current_form_fields = []
            in_form = True
        elif in_form and any(
            role in stripped.lower()
            for role in ("textbox", "combobox", "checkbox", "radio", "spinbutton")
        ):
            # Extract the field name.
            name_match = re.search(r'"([^"]*)"', stripped)
            if name_match:
                current_form_fields.append(name_match.group(1))

    if in_form and current_form_fields:
        forms.append(FormInfo(fields=current_form_fields))

    return forms


def _extract_navigation_links(snapshot_result: dict[str, Any]) -> list[NavigationLink]:
    """Extract navigation links from the snapshot."""
    links: list[NavigationLink] = []
    raw = snapshot_result.get("raw", "")
    if not raw:
        return links

    in_nav = False
    for line in raw.splitlines():
        stripped = line.strip()
        if "navigation" in stripped.lower() and stripped.startswith("-"):
            in_nav = True
            continue
        if in_nav and "link" in stripped.lower():
            name_match = re.search(r'"([^"]*)"', stripped)
            if name_match:
                links.append(NavigationLink(
                    text=name_match.group(1),
                    href="",  # href not directly in a11y tree
                    role="link",
                ))
        elif in_nav and stripped.startswith("-") and "navigation" not in stripped.lower():
            # Left the nav section.
            if not any(role in stripped.lower() for role in ("link", "list", "listitem")):
                in_nav = False

    return links


def _build_tree_summary(snapshot_result: dict[str, Any]) -> str:
    """Build a condensed accessibility tree summary for LLM context."""
    raw = snapshot_result.get("raw", "")
    if not raw:
        return ""

    # Truncate to reasonable size for LLM context.
    lines = raw.splitlines()
    if len(lines) > 200:
        # Keep first 150 lines + last 50 lines with truncation marker.
        summary_lines = lines[:150] + ["...[truncated]..."] + lines[-50:]
        return "\n".join(summary_lines)
    return raw
