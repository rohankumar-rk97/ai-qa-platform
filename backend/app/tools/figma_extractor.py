"""Extract Figma URLs from Azure DevOps work item fields.

Scans the work item description, comments, linked items, and attachment
metadata to find Figma file/design/proto URLs. Returns a deduplicated
list of URLs suitable for passing to the FigmaClient.

This is a pure utility — no I/O, no async, no external dependencies beyond
the WorkItem model.
"""

from __future__ import annotations

import re
from html import unescape
from urllib.parse import unquote

from backend.app.tools.azure_devops import WorkItem

# Matches Figma URLs in plain text or HTML href attributes.
# Captures: https://[www.]figma.com/(file|design|proto)/{key}[/optional-title][?params]
_FIGMA_URL_RE = re.compile(
    r"https?://(?:www\.)?figma\.com/(?:file|design|proto)/[a-zA-Z0-9]+[^\s\"'<>\]\)]*",
    re.IGNORECASE,
)

# HTML href extraction — finds URLs inside href="..." attributes.
_HREF_RE = re.compile(
    r'href\s*=\s*["\']([^"\']+)["\']',
    re.IGNORECASE,
)


def extract_figma_urls(work_item: WorkItem) -> list[str]:
    """Extract all unique Figma URLs from a work item.

    Searches across:
      - work_item.description (may contain HTML entities or href attributes)
      - work_item.comments[].text
      - work_item.linked_items[].url (external links)
      - work_item.attachments[].name (sometimes Figma links are in filenames)
      - work_item.attachments[].url

    Args:
        work_item: The Azure DevOps work item to scan.

    Returns:
        Deduplicated list of Figma URLs found, preserving discovery order.
    """
    found: list[str] = []
    seen: set[str] = set()

    # Collect all text sources to scan
    text_sources: list[str] = []

    # Description — prefer raw HTML (preserves href attributes with full URLs)
    # over plain text (where link text may be truncated with ellipsis).
    if work_item.description_html:
        text_sources.append(work_item.description_html)
    elif work_item.description:
        text_sources.append(work_item.description)

    # Comments
    for comment in work_item.comments:
        if comment.text:
            text_sources.append(comment.text)

    # Linked items (check the URL field directly)
    for link in work_item.linked_items:
        if link.url:
            text_sources.append(link.url)

    # Attachment metadata (name and url fields)
    for attachment in work_item.attachments:
        if attachment.name:
            text_sources.append(attachment.name)
        if attachment.url:
            text_sources.append(attachment.url)

    # Scan each text source for Figma URLs
    for text in text_sources:
        urls = _extract_from_text(text)
        for url in urls:
            normalized = _normalize_url(url)
            # Skip URLs truncated by Azure DevOps (ellipsis in link text)
            if _is_truncated(normalized):
                continue
            key = _dedup_key(normalized)
            if key not in seen:
                seen.add(key)
                found.append(normalized)

    return found


def _extract_from_text(text: str) -> list[str]:
    """Extract Figma URLs from a text string (handles HTML and plain text)."""
    urls: list[str] = []

    # First, extract URLs from href attributes (handles HTML content)
    for href_match in _HREF_RE.finditer(text):
        href_value = href_match.group(1)
        # Decode HTML entities in href value
        decoded = unescape(href_value)
        figma_urls = _FIGMA_URL_RE.findall(decoded)
        urls.extend(figma_urls)

    # Then scan the full text (handles plain text and any URLs not in hrefs)
    # Decode HTML entities first for plain text scanning
    plain = unescape(text)
    urls.extend(_FIGMA_URL_RE.findall(plain))

    return urls


def _normalize_url(url: str) -> str:
    """Normalize a Figma URL for deduplication.

    Strips trailing whitespace/punctuation that might have been captured,
    decodes URL-encoded characters, and ensures consistent scheme.
    """
    # Strip trailing characters that are unlikely part of the URL
    cleaned = url.rstrip(".,;:!?)>]}")

    # Decode any HTML entities that slipped through
    cleaned = unescape(cleaned)

    # URL-decode percent-encoded characters for normalization
    cleaned = unquote(cleaned)

    # Ensure https
    if cleaned.startswith("http://"):
        cleaned = "https://" + cleaned[7:]

    return cleaned


def _is_truncated(url: str) -> bool:
    """Detect URLs truncated by Azure DevOps (ending with ellipsis character)."""
    return "\u2026" in url or url.endswith("...")


def _dedup_key(url: str) -> str:
    """Generate a case-insensitive deduplication key for Figma URLs.

    Figma file keys and URL paths are case-insensitive for routing purposes.
    Azure DevOps title attributes often lowercase the entire URL.
    """
    return url.lower()
