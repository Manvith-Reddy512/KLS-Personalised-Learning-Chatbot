import logging

from fastapi import APIRouter, Depends

from app.config import RetrievalSettings
from app.dependencies import get_cfg, get_embedder, get_searcher
from app.schemas import SearchHit, SearchRequest, SearchResponse
from app.searcher import Searcher
from shared.common.internal import require_internal_key

logger = logging.getLogger("retrieval")
router = APIRouter(prefix="/api/v1", tags=["retrieval"], dependencies=[Depends(require_internal_key)])


@router.post("/search", response_model=SearchResponse, summary="Semantic search over one user's documents",
             description="Embeds the query with the configured embedding provider and returns the most similar chunks, best first. "
                         "Results are ALWAYS restricted to `owner_id`; callers (the chat orchestrator) must take it "
                         "from the authenticated user, never from client input. An empty list means nothing relevant "
                         "was found (or nothing is ingested yet). Requires `X-Internal-Key`.")
async def search(body: SearchRequest, embedder=Depends(get_embedder), searcher: Searcher = Depends(get_searcher),
                 cfg: RetrievalSettings = Depends(get_cfg)):
    top_k = min(body.top_k or cfg.default_top_k, cfg.max_top_k)
    if not body.document_ids:
        # Empty scope is intentionally no-access, not a request to search every user document.
        return SearchResponse(query=body.query, count=0, results=[])
    vector = await embedder.embed_query(body.query)
    raw = await searcher.search(vector, body.owner_id, top_k, body.min_score, body.document_ids)
    hits = []
    for point in raw:
        p = point.get("payload") or {}
        if not p.get("text") or not p.get("document_id"):
            continue  # malformed point: never surface it
        hits.append(SearchHit(chunk_id=str(point["id"]), document_id=p["document_id"], filename=p.get("filename", ""),
                              page=p.get("page"), chunk_index=p.get("chunk_index"), text=p["text"],
                              score=float(point["score"])))
    logger.info("Search by %s: %d hit(s), top_k=%d, min_score=%s", body.owner_id, len(hits), top_k, body.min_score)
    return SearchResponse(query=body.query, count=len(hits), results=hits)
