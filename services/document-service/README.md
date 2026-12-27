# Document Service  (host port 8002)

Upload, list, update, download and delete study documents. Files → S3-compatible storage (Silo, bucket `documents`), metadata → MongoDB `documents`. Starts ingestion automatically after an upload. Swagger: `http://localhost:8002/docs`.

**Auth:** users send `Authorization: Bearer <token>` from user-service; this service validates it by calling `user-service /api/v1/users/me` (no shared JWT secret). Every document belongs to its owner; other users get `404`.

| Method | Path | Description |
|---|---|---|
| POST | `/api/v1/documents` | Multipart upload: `file` (PDF/DOCX/PPTX/TXT (≤ `MAX_UPLOAD_MB`) or PNG/JPEG (≤ `MAX_IMAGE_UPLOAD_MB`; OCR)), optional `title`, `description`, `tags` (comma-separated) → `201` |
| GET | `/api/v1/documents?status=&limit=&offset=` | My documents, newest first |
| GET | `/api/v1/documents/{id}` | Metadata + ingestion `status` |
| PATCH | `/api/v1/documents/{id}` | Update `title`, `description`, `tags` |
| GET | `/api/v1/documents/{id}/download` | Original file |
| POST | `/api/v1/documents/{id}/ingest` | (Re)start ingestion → `202` |
| DELETE | `/api/v1/documents/{id}` | Remove vectors, file and record → `204` (safe to retry) |
| PATCH | `/internal/v1/documents/{id}/status` | Ingestion callback (needs `X-Internal-Key`) |

Status lifecycle: `uploaded → queued → processing → ready | failed`. Errors: `unsupported_file_type` / `file_content_mismatch` 415, `file_too_large` 413, `empty_file` 422, `duplicate_document` 409 (same file, same user), `document_not_found` 404, `ingestion_in_progress` 409.

Env: `MAX_UPLOAD_MB` (25), `INTERNAL_API_KEY`, plus shared `S3_*`, `MONGO_*`. Tests: `pytest services/document-service/tests` (36 offline) · opt-in real-S3 test: `KLS_INTEGRATION=1`.
