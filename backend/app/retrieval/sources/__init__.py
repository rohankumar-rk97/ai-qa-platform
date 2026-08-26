"""Knowledge sources — pluggable loaders for different content origins.

Each source implements the KnowledgeSource protocol and produces
KnowledgeDocument instances ready for the indexing pipeline.

Available sources:
  - FilesystemSource: Loads documents from a local directory tree
  - GitRepositorySource: Loads documents from a git repository (cloned workspace)
"""

from backend.app.retrieval.sources.filesystem import FilesystemSource
from backend.app.retrieval.sources.git_repo import GitRepositorySource

__all__ = [
    "FilesystemSource",
    "GitRepositorySource",
]
