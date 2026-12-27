import hashlib
import logging
import uuid
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile

from app.clients import EmbeddingClient, IngestionClient
from app.config import DocumentSettings
from app.dependencies import get_cfg, get_current_user, get_embedding, get_ingestion, get_repo, get_storage
from app.files import validate_upload
from app.repository import DocumentRepository, utcnow
from app.schemas import DocStatus, DocumentList, DocumentOut, DocumentUpdate, clean_tags, to_out
from shared.common.errors import AppError
from shared.common.storage import S3ObjectStorage

logger = logging.getLogger("documents")
router = APIRouter(prefix="/api/v1/documents", tags=["documents"])

_RETRY_HINT = "Ingestion service unavailable. Retry with POST /api/v1/documents/{id}/ingest"


async def _get_owned(repo: DocumentRepository, doc_id: str, user: dict) -> dict:
    doc = await repo.get(doc_id, owner_id=user["id"])
    if doc is None:
        raise AppError(404, "document_not_found", "Document not found")
    return doc


def _parse_tags(raw: Optional[str]) -> list[str]:
    tags = clean_tags((raw or "").split(","))
    if len(tags) > 20 or any(len(t) > 40 for t in tags):
        raise AppError(422, "invalid_tags", "At most 20 tags of up to 40 characters each")
    return tags


async def start_ingestion(doc: dict, repo: DocumentRepository, ingestion: IngestionClient, raise_on_failure: bool) -> dict:
    """Ask ingestion-service to process the document and mark it queued.
    The queued transition is conditional so it can never overwrite a status that ingestion already advanced."""
    try:
        await ingestion.create_job(doc)
    except AppError as exc:
        logger.warning("Ingestion not started for %s: %s", doc["_id"], exc.message)
        if raise_on_failure:
            raise
        return await repo.update_status(doc["_id"], "uploaded", detail=_RETRY_HINT, not_in=["deleting"]) or doc
    updated = await repo.update_status(doc["_id"], "queued", only_if_in=["uploaded", "failed", "ready"])
    return updated or await repo.get(doc["_id"]) or doc


@router.post(
    "", response_model=DocumentOut, status_code=201, summary="Upload a document",
    description="Multipart upload of a PDF, DOCX, PPTX, TXT, PNG or JPEG file. Images are OCR-processed. "
                "The file is stored in object storage, metadata is saved, and ingestion (extract/OCR → chunk → embed) "
                "is started automatically. "
                "Poll `GET /documents/{id}` until `status` is `ready` or `failed`.",
    responses={409: {"description": "Same file already uploaded"}, 413: {"description": "File too large"},
               415: {"description": "Unsupported or mismatching file type"}},
)
async def upload_document(
    file: UploadFile = File(..., description="PDF, DOCX, PPTX, TXT, PNG or JPEG; images up to 10 MB"),
    title: Optional[str] = Form(None, max_length=200),
    description: Optional[str] = Form(None, max_length=1000),
    tags: Optional[str] = Form(None, description="Comma-separated tags"),
    user: dict = Depends(get_current_user),
    cfg: DocumentSettings = Depends(get_cfg),
    repo: DocumentRepository = Depends(get_repo),
    storage: S3ObjectStorage = Depends(get_storage),
    ingestion: IngestionClient = Depends(get_ingestion),
):
    filename_ext = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)
    ext = f".{filename_ext[-1].lower()}" if len(filename_ext) == 2 else ""
    image_upload = ext in {".png", ".jpg", ".jpeg"}
    max_mb = cfg.max_image_upload_mb if image_upload else cfg.max_upload_mb
    max_bytes = max_mb * 1024 * 1024
    data = await file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise AppError(413, "file_too_large", f"File exceeds the {max_mb} MB limit")
    if not data:
        raise AppError(422, "empty_file", "The uploaded file is empty")
    safe_name, _ext, content_type = validate_upload(file.filename or "", data)
    tag_list = _parse_tags(tags)

    digest = hashlib.sha256(data).hexdigest()
    existing = await repo.find_by_hash(user["id"], digest)
    if existing:
        raise AppError(409, "duplicate_document", f"You already uploaded this file (document id {existing['_id']})")

    doc_id = str(uuid.uuid4())
    key = f"{user['id']}/{doc_id}/{safe_name}"
    await storage.put(key, data, content_type)
    now = utcnow()
    doc = {
        "_id": doc_id, "owner_id": user["id"], "title": (title or "").strip() or safe_name.rsplit(".", 1)[0],
        "filename": safe_name, "content_type": content_type, "size_bytes": len(data), "sha256": digest,
        "storage_key": key, "description": (description or "").strip() or None, "tags": tag_list,
        "status": "uploaded", "status_detail": None, "chunk_count": None, "page_count": None,
        "created_at": now, "updated_at": now, "ready_at": None,
    }
    try:
        await repo.create(doc)
    except Exception:
        try:
            await storage.delete(key)  # do not leave an orphaned object behind
        except Exception:
            logger.exception("Could not remove orphaned object %s", key)
        raise
    doc = await start_ingestion(doc, repo, ingestion, raise_on_failure=False)
    logger.info("Document %s uploaded by %s (%d bytes, status=%s)", doc_id, user["id"], len(data), doc["status"])
    return to_out(doc)


@router.get("", response_model=DocumentList, summary="List my documents (newest first)")
async def list_documents(
    status: Optional[DocStatus] = Query(None, description="Filter by status"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    user: dict = Depends(get_current_user),
    repo: DocumentRepository = Depends(get_repo),
):
    items, total = await repo.list(user["id"], status, limit, offset)
    return DocumentList(items=[to_out(d) for d in items], total=total, limit=limit, offset=offset)


@router.get("/{doc_id}", response_model=DocumentOut, summary="Get document metadata and ingestion status")
async def get_document(doc_id: str, user: dict = Depends(get_current_user), repo: DocumentRepository = Depends(get_repo)):
    return to_out(await _get_owned(repo, doc_id, user))


@router.patch("/{doc_id}", response_model=DocumentOut, summary="Update title, description or tags")
async def update_document(
    doc_id: str, body: DocumentUpdate,
    user: dict = Depends(get_current_user), repo: DocumentRepository = Depends(get_repo),
):
    fields = body.model_dump(exclude_none=True)
    if not fields:
        raise AppError(422, "no_fields_to_update", "Provide at least one field to update")
    updated = await repo.update_fields(doc_id, user["id"], fields)
    if updated is None:
        raise AppError(404, "document_not_found", "Document not found")
    return to_out(updated)


@router.get("/{doc_id}/download", summary="Download the original file")
async def download_document(
    doc_id: str, user: dict = Depends(get_current_user),
    repo: DocumentRepository = Depends(get_repo), storage: S3ObjectStorage = Depends(get_storage),
):
    doc = await _get_owned(repo, doc_id, user)
    data = await storage.get(doc["storage_key"])
    ascii_name = doc["filename"].encode("ascii", "ignore").decode().replace('"', "") or "download"
    disposition = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(doc['filename'])}"
    return Response(content=data, media_type=doc["content_type"], headers={"Content-Disposition": disposition})


@router.post("/{doc_id}/ingest", response_model=DocumentOut, status_code=202,
             summary="(Re)start ingestion", description="Use after a failure, or to re-index with new settings.")
async def reingest(
    doc_id: str, user: dict = Depends(get_current_user),
    repo: DocumentRepository = Depends(get_repo), ingestion: IngestionClient = Depends(get_ingestion),
):
    doc = await _get_owned(repo, doc_id, user)
    if doc["status"] in ("queued", "processing"):
        raise AppError(409, "ingestion_in_progress", "This document is already being processed")
    return to_out(await start_ingestion(doc, repo, ingestion, raise_on_failure=True))


@router.delete("/{doc_id}", status_code=204, summary="Delete a document, its file and its vectors",
               description="Safe to retry: the document is hidden immediately, then vectors, the stored file and "
                           "finally the record are removed. If a step fails the call returns an error and can be repeated.")
async def delete_document(
    doc_id: str, user: dict = Depends(get_current_user),
    repo: DocumentRepository = Depends(get_repo), storage: S3ObjectStorage = Depends(get_storage),
    embedding: EmbeddingClient = Depends(get_embedding),
):
    doc = await repo.get(doc_id, owner_id=user["id"], include_deleting=True)
    if doc is None:
        raise AppError(404, "document_not_found", "Document not found")
    await repo.update_status(doc_id, "deleting", detail="Deletion in progress")
    await embedding.delete_vectors(doc_id)      # must succeed, otherwise deleted content could still be retrieved
    await storage.delete(doc["storage_key"])
    await repo.delete(doc_id)
    logger.info("Document %s deleted by %s", doc_id, user["id"])
    return Response(status_code=204)
