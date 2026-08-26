"""Test Registry Sync Script.

Parses test repositories via AST to populate config/knowledge/test_registry/ YAML files.
Used by the Phase 1 DeduplicationAgent to compare generated tests against existing automation.

Usage:
  python scripts/sync_test_registry.py --repo voya-playwright-automation --full
  python scripts/sync_test_registry.py --repo voya-playwright-automation --since <commit>
  python scripts/sync_test_registry.py --list-repos

Requires the target repository to be cloned locally (or accessible via the configured
local_repos_path / repository_workspace_root).
"""

from __future__ import annotations

import argparse
import ast
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path

import yaml

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
_log = logging.getLogger(__name__)

# ─── Configuration ────────────────────────────────────────────────────────────

REGISTRY_DIR = Path("config/knowledge/test_registry")
DEFAULT_LOCAL_REPOS = Path("/mnt/repos")  # Docker mount point; override with --repos-path


# ─── AST Parsing ──────────────────────────────────────────────────────────────


def parse_test_file(file_path: Path, repo_root: Path) -> dict | None:
    """Parse a single test file and extract class/method metadata."""
    try:
        source = file_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(file_path))
    except (SyntaxError, UnicodeDecodeError) as exc:
        _log.warning("Skipping %s: %s", file_path, exc)
        return None

    relative_path = str(file_path.relative_to(repo_root))
    classes: list[dict] = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        if not node.name.startswith("Test"):
            continue

        # Extract page object imports
        page_objects_used: list[str] = []
        for item in ast.walk(tree):
            if isinstance(item, ast.ImportFrom) and item.module and "page" in item.module.lower():
                for alias in item.names:
                    if alias.name.endswith("Page"):
                        page_objects_used.append(alias.name)

        cases: list[dict] = []
        for method in node.body:
            if not isinstance(method, ast.FunctionDef):
                continue
            if not method.name.startswith("test_"):
                continue

            # Extract markers from decorators
            markers: list[str] = []
            for decorator in method.decorator_list:
                if isinstance(decorator, ast.Attribute) and isinstance(decorator.value, ast.Attribute):
                    if hasattr(decorator.value, "attr"):
                        markers.append(decorator.value.attr)
                elif isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute):
                    if hasattr(decorator.func, "attr") and decorator.func.attr == "mark":
                        pass
                    elif hasattr(decorator.func, "attr"):
                        markers.append(decorator.func.attr)

            # Extract docstring
            docstring = ast.get_docstring(method) or ""

            # Build title from method name
            title = method.name.replace("test_", "").replace("_", " ").capitalize()
            if docstring:
                title = docstring.split("\n")[0].strip()

            # Generate coverage descriptions from method name + docstring
            covers = _infer_covers(method.name, docstring)

            # Keywords from method name
            keywords = [w for w in method.name.replace("test_", "").split("_") if len(w) > 2]

            cases.append({
                "method": method.name,
                "title": title,
                "markers": markers,
                "surface": "ui",  # Default; could be inferred from imports
                "stability": "stable",
                "covers": covers,
                "keywords": keywords,
            })

        if cases:
            classes.append({
                "path": relative_path,
                "class_name": node.name,
                "page_objects_used": list(set(page_objects_used)),
                "cases": cases,
            })

    return {"test_files": classes} if classes else None


def parse_page_objects(repo_root: Path) -> list[dict]:
    """Parse page object files from the apps/ directory."""
    page_objects: list[dict] = []
    apps_dir = repo_root / "apps"
    if not apps_dir.exists():
        return page_objects

    for page_file in apps_dir.rglob("*_page.py"):
        try:
            source = page_file.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(page_file))
        except (SyntaxError, UnicodeDecodeError):
            continue

        relative_path = str(page_file.relative_to(repo_root))
        elements_path = str(page_file).replace("_page.py", "_elements.py")
        elements_relative = (
            str(Path(elements_path).relative_to(repo_root))
            if Path(elements_path).exists()
            else None
        )

        # Count selectors in elements file
        selectors_count = 0
        if Path(elements_path).exists():
            try:
                el_source = Path(elements_path).read_text(encoding="utf-8")
                el_tree = ast.parse(el_source)
                for node in ast.walk(el_tree):
                    if isinstance(node, ast.Assign):
                        selectors_count += 1
            except (SyntaxError, UnicodeDecodeError):
                pass

        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            if not node.name.endswith("Page"):
                continue

            actions = [
                m.name
                for m in node.body
                if isinstance(m, ast.FunctionDef) and not m.name.startswith("_")
            ]

            page_objects.append({
                "class_name": node.name,
                "module": relative_path,
                "elements_module": elements_relative,
                "actions": actions,
                "selectors_count": selectors_count,
            })

    return page_objects


def _infer_covers(method_name: str, docstring: str) -> list[str]:
    """Infer what behavior a test covers from its name and docstring."""
    covers: list[str] = []
    clean_name = method_name.replace("test_", "").replace("_", " ")

    if docstring:
        # Use first line of docstring as primary coverage
        covers.append(docstring.split("\n")[0].strip())
    else:
        covers.append(clean_name.capitalize())

    # Add action-based inference
    if "login" in method_name:
        covers.append("Authentication flow verification")
    if "error" in method_name or "invalid" in method_name:
        covers.append("Error handling validation")
    if "navigation" in method_name or "navigate" in method_name:
        covers.append("Navigation flow verification")

    return covers[:3]  # Cap at 3 coverage items


# ─── Domain Detection ─────────────────────────────────────────────────────────


def detect_domain(file_path: str) -> str:
    """Infer the domain from the test file path."""
    parts = Path(file_path).parts
    # Pattern: tests/{product}/{domain}/test_*.py
    if len(parts) >= 3 and parts[0] == "tests":
        return parts[2] if len(parts) > 3 else parts[1]
    # Fallback: use parent directory name
    return Path(file_path).parent.name or "unknown"


# ─── Sync Logic ───────────────────────────────────────────────────────────────


def sync_repository(repo_name: str, repo_path: Path) -> None:
    """Full sync: parse all tests and page objects, write registry files."""
    _log.info("Syncing repository: %s from %s", repo_name, repo_path)

    if not repo_path.exists():
        _log.error("Repository path does not exist: %s", repo_path)
        sys.exit(1)

    # Parse all test files
    test_dir = repo_path / "tests"
    if not test_dir.exists():
        _log.warning("No tests/ directory found in %s", repo_path)
        return

    # Group by domain
    domain_data: dict[str, dict] = {}
    for test_file in test_dir.rglob("test_*.py"):
        result = parse_test_file(test_file, repo_path)
        if not result:
            continue

        for tf in result["test_files"]:
            domain = detect_domain(tf["path"])
            if domain not in domain_data:
                domain_data[domain] = {
                    "domain": domain,
                    "source_repo": repo_name,
                    "last_synced": datetime.now(UTC).isoformat(),
                    "sync_commit": "local",
                    "test_files": [],
                    "page_objects_available": [],
                }
            domain_data[domain]["test_files"].append(tf)

    # Parse page objects
    page_objects = parse_page_objects(repo_path)

    # Assign page objects to domains based on path
    for po in page_objects:
        domain = detect_domain(po["module"])
        if domain in domain_data:
            domain_data[domain]["page_objects_available"].append(po)
        elif domain_data:
            # Add to the first domain as fallback
            next(iter(domain_data.values()))["page_objects_available"].append(po)

    # Write registry files
    REGISTRY_DIR.mkdir(parents=True, exist_ok=True)
    for domain, data in domain_data.items():
        output_path = REGISTRY_DIR / f"{domain}.yaml"
        output_path.write_text(
            yaml.safe_dump(data, sort_keys=False, default_flow_style=False, allow_unicode=True),
            encoding="utf-8",
        )
        test_count = sum(len(tf["cases"]) for tf in data["test_files"])
        _log.info("  %s: %d tests, %d page objects → %s",
                  domain, test_count, len(data["page_objects_available"]), output_path)

    total_tests = sum(
        len(c)
        for d in domain_data.values()
        for tf in d["test_files"]
        for c in [tf["cases"]]
    )
    _log.info("Sync complete: %d domains, %d total tests", len(domain_data), total_tests)


# ─── CLI ──────────────────────────────────────────────────────────────────────


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Sync test registry from automation repositories"
    )
    parser.add_argument("--repo", required=True, help="Repository name (e.g., voya-playwright-automation)")
    parser.add_argument("--repos-path", type=Path, default=DEFAULT_LOCAL_REPOS, help="Path to local repos")
    parser.add_argument("--full", action="store_true", help="Full sync (default)")
    parser.add_argument("--since", type=str, help="Delta sync from commit (not yet implemented)")

    args = parser.parse_args()

    repo_path = args.repos_path / args.repo
    if not repo_path.exists():
        # Try alternative paths
        alt_paths = [
            Path.cwd().parent / args.repo,
            Path.home() / "Documents" / "Git" / args.repo,
        ]
        for alt in alt_paths:
            if alt.exists():
                repo_path = alt
                break

    if args.since:
        _log.warning("Delta sync (--since) not yet implemented; falling back to full sync")

    sync_repository(args.repo, repo_path)


if __name__ == "__main__":
    main()
