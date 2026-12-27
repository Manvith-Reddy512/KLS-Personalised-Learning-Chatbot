# Ingestion Service  (host port 8003)

Pipeline per document: read file from S3 → extract text → chunk → embed + store (embedding-service) → report status to document-service. Jobs are queued in Redis (`ingestion:queue`) and recorded in MongoDB `ingestion_jobs`; one in-process worker consumes them. Internal service: every `/api/v1` route needs `X-Internal-Key`. Swagger: `http://localhost:8003/docs`.

| Method | Path | Description |
|---|---|---|
| POST | `/api/v1/jobs` | `{document_id, owner_id, filename, storage_key, content_type}` → `202`; idempotent while a job is queued/processing |
| GET | `/api/v1/jobs/{id}` | Job status, attempts, error, stats |
| GET | `/api/v1/jobs?document_id=` | Jobs of a document |

**Extraction:** PDF (pypdf, per page), DOCX (paragraphs + tables), PPTX (per slide, true slide order), TXT (UTF-8/UTF-16/cp1252), and PNG/JPEG. Pages with fewer than `PDF_OCR_MIN_CHARS` embedded characters are rendered by PDFium and OCR-processed with Tesseract. OCR is configurable with `PDF_OCR_ENABLED`, `PDF_OCR_DPI`, `PDF_OCR_MIN_CHARS`, and `OCR_LANGUAGE` (default `eng`). Chunks never cross a page/slide, so each carries its page number for citations.

**Chunking:** `CHUNK_SIZE=1000` characters, `CHUNK_OVERLAP=150`; splits on paragraphs → lines → sentences → words.

**Reliability:** transient failures (embedding/LLM/document-service 502/503/504) are retried 3× with backoff; permanent ones fail the job with a code (`corrupt_file`, `no_extractable_text`, `too_many_pages`, `file_not_found`, …) shown to the user in `status_detail`. If a document is deleted mid-job, its vectors are removed and the job is `cancelled`. After a restart, interrupted jobs are re-queued. Run **one replica** of this service.

Env: `CHUNK_SIZE`, `CHUNK_OVERLAP`, `PDF_OCR_ENABLED`, `PDF_OCR_DPI`, `PDF_OCR_MIN_CHARS`, `OCR_LANGUAGE`, `INTERNAL_API_KEY`, shared `REDIS_URL`, `S3_*`, service URLs. Tests: `pytest services/ingestion-service/tests` (see test files for current coverage) · opt-in real-Redis test: `KLS_INTEGRATION=1` · full live check: `scripts/test-pipeline.ps1`.
