import logging

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.dependencies import get_repo
from app.repository import DocumentRepository
from app.schemas import StatusUpdate
from shared.common.errors import AppError
from shared.common.internal import require_internal_key

logger = logging.getLogger("documents.internal")
router = APIRouter(prefix="/internal/v1", tags=["internal"], dependencies=[Depends(require_internal_key)],
                   include_in_schema=True)


class ValidateScopeRequest(BaseModel):
    owner_id: str = Field(min_length=1, max_length=64)
    document_ids: list[str] = Field(default_factory=list, max_length=20)


@router.post("/documents/validate-scope", summary="Validate conversation document scope")
async def validate_scope(body: ValidateScopeRequest, repo: DocumentRepository = Depends(get_repo)):
    # Fail closed: every selected document must belong to this owner and be fully indexed.
    for document_id in dict.fromkeys(body.document_ids):
        doc = await repo.get(document_id, owner_id=body.owner_id)
        if doc is None:
            raise AppError(404, "document_not_found", "One or more selected documents are unavailable")
        if doc.get("status") != "ready":
            raise AppError(409, "document_not_ready", "All selected documents must finish processing before use")
    return {"document_ids": list(dict.fromkeys(body.document_ids))}


@router.patch("/documents/{doc_id}/status", summary="Ingestion progress callback (service-to-service)",
              description="Requires the `X-Internal-Key` header. Returns 404 if the document no longer exists and "
                          "409 if it is being deleted, so ingestion can stop and clean up.")
async def update_status(doc_id: str, body: StatusUpdate, repo: DocumentRepository = Depends(get_repo)):
    doc = await repo.get(doc_id, include_deleting=True)
    if doc is None:
        raise AppError(404, "document_not_found", "Document not found")
    fields = {k: v for k, v in (("chunk_count", body.chunk_count), ("page_count", body.page_count)) if v is not None}
    updated = await repo.update_status(doc_id, body.status, detail=body.detail, fields=fields, not_in=["deleting"])
    if updated is None:
        raise AppError(409, "document_deleting", "Document is being deleted")
    logger.info("Document %s -> %s", doc_id, body.status)
    return {"id": doc_id, "status": updated["status"]}
