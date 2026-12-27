# Retrieval Service  (host port 8005)

Semantic search over the chunks stored in Qdrant, **always scoped to one user**. Embeds the query through embedding-service (`input_type=query`) and searches Qdrant directly over REST. Internal service: `/api/v1` routes need `X-Internal-Key`. Swagger: `http://localhost:8005/docs`.

| Method | Path | Description |
|---|---|---|
| POST | `/api/v1/search` | `{query, owner_id, top_k?, min_score?, document_ids?}` → `{query, count, results[{chunk_id, document_id, filename, page, chunk_index, text, score}]}` |

- Every Qdrant query carries an `owner_id` filter; `document_ids` can only narrow it further, so another user's document ids return nothing.
- `owner_id` must come from the authenticated user (the orchestrator does this). Never expose this service to end users.
- Empty `results` = nothing relevant, or nothing ingested yet (a missing collection is not an error).
- `top_k` defaults to 6 (max 20). Scores are cosine similarities.

Tests: `pytest services/retrieval-service/tests` (17 offline) · opt-in real-Qdrant test (owner isolation, filters, threshold): `KLS_INTEGRATION=1`.
