# Retrieval

## Pipeline

```text
Source → Document loader → Chunker → Embedding → PostgreSQL/pgvector → Retriever
```

## Initial sources

1. Repository code (`.java`, `.py`, `.js`, `.ts`, `.json`, `.yaml`, `.yml`, `.xml`, `.md`)
2. Existing test cases
3. Documentation

## Abstractions interfaces

- `VectorStore` — upsert/query; pgvector today, Azure AI Search later
- `EmbeddingService` — model-versioned embeddings
- Retrievers: repository, testcase, documentation

## Metadata retained

`file`, `language`, `package/module`, `class`, `method`, `imports`, relationships where detectable.

## How to add a knowledge source

1. Add a loader + chunking strategy
2. Register an ingestion job
3. Expose a retriever implementing the shared protocol
4. Cite `source_uri` on every `KnowledgeItem`
