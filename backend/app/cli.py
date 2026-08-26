"""CLI entrypoints for local preflight (doctor) and utilities."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def _mask(value: str) -> str:
    if len(value) <= 8:
        return "***"
    return f"{value[:4]}…{value[-4:]}"


def _check(label: str, ok: bool, detail: str = "") -> None:
    status = "OK" if ok else "FAIL"
    suffix = f" — {detail}" if detail else ""
    print(f"[{status}] {label}{suffix}")


def _warn(label: str, detail: str) -> None:
    print(f"[WARN] {label} — {detail}")


def cmd_doctor(_: argparse.Namespace) -> int:
    from backend.app.catalog import load_catalog
    from backend.app.core.config import get_settings
    from backend.app.core.exceptions import ConfigurationError
    from backend.app.knowledge import list_knowledge_products
    from backend.app.tools.ado_auth import resolve_ado_credential

    failures = 0
    try:
        settings = get_settings()
        _check("Settings", True, f"APP_ENV={settings.app_env.value}")
    except Exception as exc:
        _check("Settings", False, str(exc))
        return 1

    key = (
        settings.cursor_api_key.get_secret_value()
        if settings.cursor_api_key is not None
        else ""
    )
    if key.strip():
        _check("CURSOR_API_KEY", True, _mask(key.strip()))
        _check("CURSOR_MODEL", True, settings.cursor_model)
        try:
            from cursor_sdk import Cursor

            models = Cursor.models.list(api_key=key.strip())
            ids = [str(getattr(item, "id", "") or "") for item in (models or [])]
            ids = [item_id for item_id in ids if item_id]
            sample = ", ".join(ids[:5]) or "ok"
            _check(
                "Cursor API",
                True,
                f"models.list ok ({sample}{'…' if len(ids) > 5 else ''})",
            )
            # "auto" is always valid (server-resolved); account lists may show
            # auto-smart/default instead of the literal id.
            known = {"auto", "auto-smart", "default", *ids}
            if settings.cursor_model not in known:
                _warn(
                    "CURSOR_MODEL",
                    f"{settings.cursor_model!r} not in models.list for this account",
                )
        except Exception as exc:
            _check("Cursor API", False, str(exc))
            failures += 1
    else:
        _warn("CURSOR_API_KEY", "not set (required for live workflows; API boot still works)")

    try:
        catalog = load_catalog(settings.qa_catalog_path)
        _check(
            "Catalog",
            True,
            f"{settings.qa_catalog_path} org={catalog.organization()} "
            f"project={catalog.project()} repos={len(catalog.allowed_repositories())}",
        )
    except ConfigurationError as exc:
        _check("Catalog", False, str(exc))
        failures += 1
        catalog = None

    packs = list_knowledge_products(settings.knowledge_root)
    if packs:
        _check("Knowledge packs", True, f"{len(packs)} products under {settings.knowledge_root}")
    else:
        _warn("Knowledge packs", f"none found under {settings.knowledge_root}")

    if settings.automation_profile_root.resolve().is_dir():
        _check("Automation profiles", True, str(settings.automation_profile_root))
    else:
        _check("Automation profiles", False, f"missing {settings.automation_profile_root}")
        failures += 1

    try:
        credential = resolve_ado_credential(settings)
        _check("Azure DevOps auth", True, f"mode={credential.mode}")
    except ConfigurationError as exc:
        _warn("Azure DevOps auth", str(exc))

    if settings.requests_ca_bundle is not None:
        path = Path(settings.requests_ca_bundle)
        _check("REQUESTS_CA_BUNDLE", path.is_file(), str(path))
    else:
        docker_certs = Path("docker/certs")
        local_certs = Path(".certs")
        if any(docker_certs.glob("*.crt")) or (local_certs / "combined-ca-bundle.pem").is_file():
            _check("Corp TLS certs", True, "local cert bundle present")
        else:
            _warn(
                "Corp TLS",
                "no REQUESTS_CA_BUNDLE; if ADO TLS fails behind Netskope, "
                "set REQUESTS_CA_BUNDLE or add PEMs under docker/certs/",
            )

    return 1 if failures else 0


def cmd_reindex(args: argparse.Namespace) -> int:
    """Reindex knowledge for a repository from its cloned workspace."""
    import asyncio

    async def _run() -> int:
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        from backend.app.core.config import get_settings
        from backend.app.core.exceptions import ConfigurationError
        from backend.app.retrieval.embedding import (
            LiteLLMEmbeddingProvider,
        )
        from backend.app.retrieval.knowledge_indexer import KnowledgeIndexingPipeline
        from backend.app.retrieval.pgvector_store import PgVectorStore
        from backend.app.retrieval.sources.git_repo import GitRepositorySource

        settings = get_settings()

        # Validate embedding provider is configured
        if not settings.embedding_model:
            print("[FAIL] EMBEDDING_MODEL is not set — cannot index without embeddings.")
            return 1

        api_key = (
            settings.embedding_api_key.get_secret_value()
            if settings.embedding_api_key
            else None
        )
        embedding_provider = LiteLLMEmbeddingProvider(
            model=settings.embedding_model,
            api_key=api_key,
            base_url=settings.embedding_base_url,
            api_version=settings.embedding_api_version,
            dimension=settings.embedding_dimension,
        )

        engine = create_async_engine(settings.database_url, pool_pre_ping=True)
        sessions = async_sessionmaker(engine, expire_on_commit=False)

        vector_store = PgVectorStore(sessions)
        indexer = KnowledgeIndexingPipeline(
            embedder=embedding_provider,
            store=vector_store,  # type: ignore[arg-type]  # PgVectorStore satisfies KnowledgeStore at runtime
        )

        repository: str = args.repository
        workspace_path = Path(args.workspace) if args.workspace else None

        if workspace_path is None:
            # Default: look for workspace under repository_workspace_root
            workspace_path = settings.repository_workspace_root
            # Find the most recently modified workspace directory for this repo
            candidates = sorted(
                (p for p in workspace_path.iterdir() if p.is_dir()),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if not candidates:
                print(
                    f"[FAIL] No workspace found under {workspace_path}. "
                    "Pass --workspace explicitly."
                )
                return 1
            workspace_path = candidates[0]
            print(f"[INFO] Using workspace: {workspace_path}")

        if not workspace_path.is_dir():
            print(f"[FAIL] Workspace path does not exist: {workspace_path}")
            return 1

        source = GitRepositorySource(
            workspace_path,
            repository=repository,
            branch=args.branch,
        )

        try:
            if args.full:
                print(f"[INFO] Full reindex for repository={repository} ...")
                count = await indexer.index_source(source)
            else:
                print(f"[INFO] Incremental reindex for repository={repository} ...")
                count = await indexer.index_source_incremental(source)
        except (ConfigurationError, RuntimeError) as exc:
            print(f"[FAIL] Indexing failed: {exc}")
            return 1
        finally:
            await engine.dispose()

        print(f"[OK] Indexed {count} chunks for repository={repository}")
        return 0

    return asyncio.run(_run())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ai-qa")
    sub = parser.add_subparsers(dest="command", required=True)
    doctor = sub.add_parser("doctor", help="Preflight checks for local/live configuration")
    doctor.set_defaults(func=cmd_doctor)

    reindex = sub.add_parser(
        "reindex",
        help="Reindex knowledge for a repository from its cloned workspace",
    )
    reindex.add_argument("repository", help="Repository name/identifier to reindex")
    reindex.add_argument(
        "--workspace",
        help="Path to the cloned workspace directory (auto-detected if omitted)",
    )
    reindex.add_argument(
        "--branch", default="main", help="Branch name for metadata (default: main)"
    )
    reindex.add_argument(
        "--full",
        action="store_true",
        help="Force a full reindex (default: incremental with deduplication)",
    )
    reindex.set_defaults(func=cmd_reindex)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
