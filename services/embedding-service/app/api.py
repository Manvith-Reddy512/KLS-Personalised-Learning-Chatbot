import logging

from fastapi import APIRouter, Depends

from app.config import EmbeddingSettings
from app.dependencies import get_cfg, get_embedder, get_store
from app.embedder import Embedder
from app.schemas import (CollectionInfo, DeleteResponse, EmbedTextsRequest, EmbedTextsResponse, UpsertRequest,
                         UpsertResponse)
from app.vector_store import VectorStore, point_id
from shared.common.internal import require_internal_key

logger = logging.getLogger("embedding")
router = APIRouter(prefix="/api/v1", tags=["embeddings"], dependencies=[Depends(require_internal_key)])


@router.post("/embeddings", response_model=EmbedTextsResponse, summary="Embed texts with the configured embedding provider",
             description="Stateless. Use `input_type=query` for search questions (used by retrieval-service) and "
                         "`document` for passages. Requires the `X-Internal-Key` header.")
async def embed_texts(body: EmbedTextsRequest, embedder: Embedder = Depends(get_embedder),
                      cfg: EmbeddingSettings = Depends(get_cfg)):
    vectors, model = await embedder.embed(body.texts, body.input_type)
    return EmbedTextsResponse(embeddings=vectors, model=model, dimensions=cfg.embedding_dimensions)


@router.post("/vectors/upsert", response_model=UpsertResponse, summary="Embed chunks and store them in Qdrant",
             description="Idempotent: point ids derive from document_id + chunk index, so re-sending a chunk "
                         "overwrites it. Call DELETE first when re-indexing a document whose chunk count shrank.")
async def upsert_chunks(body: UpsertRequest, embedder: Embedder = Depends(get_embedder),
                        store: VectorStore = Depends(get_store), cfg: EmbeddingSettings = Depends(get_cfg)):
    vectors, model = await embedder.embed([c.text for c in body.chunks], "document")
    points = [
        {
            "id": point_id(body.document_id, c.index),
            "vector": vec,
            "payload": {"document_id": body.document_id, "owner_id": body.owner_id, "filename": body.filename,
                        "chunk_index": c.index, "page": c.page, "text": c.text},
        }
        for c, vec in zip(body.chunks, vectors)
    ]
    for i in range(0, len(points), cfg.upsert_batch_size):
        await store.upsert(points[i : i + cfg.upsert_batch_size])
    logger.info("Upserted %d chunks for document %s", len(points), body.document_id)
    return UpsertResponse(document_id=body.document_id, upserted=len(points), model=model,
                          dimensions=cfg.embedding_dimensions)


@router.delete("/vectors/documents/{document_id}", response_model=DeleteResponse,
               summary="Delete all vectors of a document (idempotent)")
async def delete_document_vectors(document_id: str, store: VectorStore = Depends(get_store)):
    await store.delete_document(document_id)
    logger.info("Deleted vectors for document %s", document_id)
    return DeleteResponse(document_id=document_id)


@router.get("/collection", response_model=CollectionInfo, summary="Collection status (point count, dimensions)")
async def collection_info(store: VectorStore = Depends(get_store), cfg: EmbeddingSettings = Depends(get_cfg)):
    return CollectionInfo(expected_dimensions=cfg.embedding_dimensions, **await store.info())
