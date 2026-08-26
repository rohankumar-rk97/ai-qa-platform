"""Load the versioned QA catalog from YAML."""

from __future__ import annotations

import threading
from pathlib import Path

import yaml

from backend.app.catalog.models import Catalog
from backend.app.core.exceptions import ConfigurationError


def load_catalog(path: Path) -> Catalog:
    resolved = path.expanduser().resolve()
    if not resolved.is_file():
        raise ConfigurationError(f"QA catalog not found: {resolved}")
    try:
        raw = yaml.safe_load(resolved.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigurationError(f"QA catalog is not valid YAML: {resolved}") from exc
    if not isinstance(raw, dict):
        raise ConfigurationError(f"QA catalog root must be a mapping: {resolved}")
    try:
        catalog = Catalog.model_validate(raw)
    except Exception as exc:
        raise ConfigurationError(f"QA catalog failed validation: {exc}") from exc
    if not catalog.azure_org or not catalog.azure_project:
        raise ConfigurationError("QA catalog requires azure_org and azure_project")
    if not catalog.allowed_repositories():
        raise ConfigurationError("QA catalog repository allowlist is empty")
    return catalog


class _CatalogCache:
    """Thread-safe mtime-aware catalog cache.

    Returns the cached Catalog as long as the file's mtime hasn't changed.
    Re-reads from disk automatically when the file is modified, eliminating
    stale catalog data without requiring a process restart.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, Catalog]] = {}

    def get(self, path: str) -> Catalog:
        resolved = Path(path).expanduser().resolve()
        resolved_str = str(resolved)
        try:
            current_mtime = resolved.stat().st_mtime
        except OSError:
            # File missing or unreadable — fall through to load_catalog
            # which will raise a descriptive ConfigurationError.
            return load_catalog(resolved)

        with self._lock:
            cached = self._cache.get(resolved_str)
            if cached is not None:
                cached_mtime, catalog = cached
                if cached_mtime == current_mtime:
                    return catalog

        # Cache miss or stale — reload outside the lock to avoid blocking.
        catalog = load_catalog(resolved)
        with self._lock:
            self._cache[resolved_str] = (current_mtime, catalog)
        return catalog

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()


_catalog_cache = _CatalogCache()


def get_catalog(path: str) -> Catalog:
    """Get the catalog, returning a cached instance when the file is unchanged."""
    return _catalog_cache.get(path)


def clear_catalog_cache() -> None:
    """Clear the catalog cache (forces reload on next access)."""
    _catalog_cache.clear()
