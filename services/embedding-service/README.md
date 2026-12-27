# Embedding Service  (host port 8004)

Turns text into vectors from the configured embedding provider and stores them in Qdrant (default local profile: 768-dimension `nomic-embed-text`, collection `document_chunks`, cosine). Embeddings are produced through **llm-service** `/v1/embed`, so switching Ollama → Bedrock needs no change here (set `EMBEDDING_DIMENSIONS` to the new model's size and use a new collection). Internal service: every `/api/v1` route needs `X-Internal-Key`. Swagger: `http://localhost:8004/docs`.

| Method | Path | Description |
|---|---|---|
| POST | `/api/v1/embeddings` | `{texts[], input_type: document\|query}` → vectors (used by retrieval for questions) |
| POST | `/api/v1/vectors/upsert` | `{document_id, owner_id, filename, chunks[{index,text,page}]}` → embeds and stores; idempotent (id = uuid5(document_id:index)) |
| DELETE | `/api/v1/vectors/documents/{document_id}` | Remove all vectors of a document (idempotent) |
| GET | `/api/v1/collection` | Point count and dimensions |

Qdrant payload per chunk: `document_id, owner_id, filename, chunk_index, page, text` (keyword-indexed: `document_id`, `owner_id`). The collection is created on first use; a size mismatch returns `409 collection_dimension_mismatch` instead of corrupting data.

Env: `EMBEDDING_DIMENSIONS` (768), `INTERNAL_API_KEY`, shared `QDRANT_URL`, `QDRANT_COLLECTION`, `LLM_SERVICE_URL`. Tests: `pytest services/embedding-service/tests` (24 offline) · opt-in real-Qdrant test: `KLS_INTEGRATION=1`.
