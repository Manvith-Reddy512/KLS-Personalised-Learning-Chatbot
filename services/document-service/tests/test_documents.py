"""Offline tests. Run from the project root:  pytest services/document-service/tests"""
import io
import zipfile

import pytest

from tests.conftest import A, B

DOCS = "/api/v1/documents"
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF"
INTERNAL = {"X-Internal-Key": "dev-internal-key-change-me"}


def make_zip(member: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(member, "<x/>")
    return buf.getvalue()


def upload(env, name="notes.txt", data=b"hello world", headers=A, **form):
    return env.client.post(DOCS, headers=headers, files={"file": (name, data, "application/octet-stream")}, data=form)


def err(r):
    return r.json()["error"]


# ---------------- upload ----------------
def test_upload_stores_file_metadata_and_queues_ingestion(env):
    r = upload(env, "My Notes.txt", b"photosynthesis", title="Biology", tags="bio, Plants,bio", description="ch1")
    j = r.json()
    assert r.status_code == 201, r.text
    assert j["status"] == "queued" and j["title"] == "Biology" and j["tags"] == ["bio", "Plants"]
    assert j["size_bytes"] == 14 and j["content_type"] == "text/plain" and len(j["sha256"]) == 64
    key = f"user-a/{j['id']}/My Notes.txt"
    assert env.storage.objects[key] == (b"photosynthesis", "text/plain")
    assert env.ingestion.jobs == [{"document_id": j["id"], "owner_id": "user-a", "filename": "My Notes.txt",
                                   "storage_key": key, "content_type": "text/plain"}]
    assert "storage_key" not in j and "owner_id" not in j


def test_upload_title_defaults_to_filename_stem(env):
    assert upload(env, "chapter1.txt").json()["title"] == "chapter1"


def test_upload_all_supported_types(env):
    for name, data in [("a.pdf", PDF), ("b.docx", make_zip("word/document.xml")),
                       ("c.pptx", make_zip("ppt/presentation.xml")), ("d.txt", b"text")]:
        assert upload(env, name, data).status_code == 201, name


@pytest.mark.parametrize("name,data,status,code", [
    ("virus.exe", b"MZ....", 415, "unsupported_file_type"),
    ("noext", b"hello", 415, "unsupported_file_type"),
    ("fake.pdf", b"not a pdf", 415, "file_content_mismatch"),
    ("fake.docx", b"plain text", 415, "file_content_mismatch"),
    ("wrong.docx", make_zip("ppt/presentation.xml"), 415, "file_content_mismatch"),
    ("bin.txt", b"abc\x00\x01\x02", 415, "file_content_mismatch"),
    ("empty.txt", b"", 422, "empty_file"),
    ("big.txt", b"x" * (1024 * 1024 + 1), 413, "file_too_large"),
])
def test_upload_rejections(env, name, data, status, code):
    r = upload(env, name, data)
    assert r.status_code == status and err(r)["code"] == code
    assert env.storage.objects == {} and env.col.docs == []  # nothing stored


def test_upload_filename_is_sanitised(env):
    r = upload(env, "../../etc/pass:wd?.txt", b"hi")
    assert r.status_code == 201 and r.json()["filename"] == "passwd.txt"
    assert all(k.startswith("user-a/") and "../" not in k for k in env.storage.objects)


def test_upload_duplicate_per_user_only(env):
    first = upload(env, "a.txt", b"same").json()
    r = upload(env, "b.txt", b"same")
    assert r.status_code == 409 and first["id"] in err(r)["message"]
    assert upload(env, "b.txt", b"same", headers=B).status_code == 201  # other user may upload it


def test_upload_requires_valid_token(env):
    assert env.client.post(DOCS, files={"file": ("a.txt", b"x")}).status_code == 401
    r = env.client.post(DOCS, headers={"Authorization": "Bearer nope"}, files={"file": ("a.txt", b"x")})
    assert r.status_code == 401 and err(r)["code"] == "invalid_token"


def test_upload_validation_errors_use_standard_envelope(env):
    r = upload(env, "a.txt", b"x", title="t" * 201)
    assert r.status_code == 422 and err(r)["code"] == "validation_error"
    assert env.client.post(DOCS, headers=A).status_code == 422
    assert upload(env, "a.txt", b"x", tags=",".join(f"t{i}" for i in range(21))).status_code == 422


def test_upload_survives_ingestion_outage(env):
    env.ingestion.fail = True
    j = upload(env, "a.txt", b"data").json()
    assert j["status"] == "uploaded" and "/ingest" in j["status_detail"]
    env.ingestion.fail = False
    r = env.client.post(f"{DOCS}/{j['id']}/ingest", headers=A)
    assert r.status_code == 202 and r.json()["status"] == "queued" and r.json()["status_detail"] is None


def test_upload_storage_failure_returns_502_and_stores_nothing(env):
    env.storage.fail_put = True
    r = upload(env)
    assert r.status_code == 502 and err(r)["code"] == "storage_unavailable" and env.col.docs == []


def test_upload_metadata_failure_removes_stored_object(env):
    async def boom(doc):
        raise RuntimeError("db down")

    env.repo.create = boom
    assert upload(env).status_code == 500
    assert env.storage.objects == {}


# ---------------- read / list ----------------
def test_get_and_isolation(env):
    doc = upload(env).json()
    assert env.client.get(f"{DOCS}/{doc['id']}", headers=A).json()["id"] == doc["id"]
    r = env.client.get(f"{DOCS}/{doc['id']}", headers=B)
    assert r.status_code == 404 and err(r)["code"] == "document_not_found"
    assert env.client.get(f"{DOCS}/missing", headers=A).status_code == 404


def test_list_pagination_filter_and_owner_scope(env):
    ids = [upload(env, f"f{i}.txt", f"content {i}".encode()).json()["id"] for i in range(5)]
    upload(env, "other.txt", b"other", headers=B)
    page = env.client.get(f"{DOCS}?limit=2&offset=0", headers=A).json()
    assert page["total"] == 5 and len(page["items"]) == 2 and page["limit"] == 2
    assert page["items"][0]["id"] == ids[-1]                      # newest first
    assert [d["id"] for d in env.client.get(f"{DOCS}?limit=2&offset=4", headers=A).json()["items"]] == [ids[0]]
    env.col.docs[0]["status"] = "ready"
    assert env.client.get(f"{DOCS}?status=ready", headers=A).json()["total"] == 1
    assert env.client.get(f"{DOCS}?status=deleting", headers=A).status_code == 422
    assert env.client.get(f"{DOCS}?limit=0", headers=A).status_code == 422


# ---------------- update ----------------
def test_update_metadata(env):
    doc = upload(env, tags="a").json()
    r = env.client.patch(f"{DOCS}/{doc['id']}", headers=A, json={"title": " New ", "tags": ["x", "X", "y"], "description": "d"})
    j = r.json()
    assert r.status_code == 200 and j["title"] == "New" and j["tags"] == ["x", "y"] and j["description"] == "d"
    assert j["filename"] == "notes.txt"


def test_update_errors(env):
    doc = upload(env).json()
    assert err(env.client.patch(f"{DOCS}/{doc['id']}", headers=A, json={}))["code"] == "no_fields_to_update"
    assert env.client.patch(f"{DOCS}/{doc['id']}", headers=A, json={"title": "  "}).status_code == 422
    assert env.client.patch(f"{DOCS}/{doc['id']}", headers=B, json={"title": "x"}).status_code == 404


# ---------------- download ----------------
def test_download_returns_original_bytes(env):
    doc = upload(env, "résumé notes.txt", b"original bytes").json()
    r = env.client.get(f"{DOCS}/{doc['id']}/download", headers=A)
    assert r.status_code == 200 and r.content == b"original bytes"
    assert r.headers["content-type"].startswith("text/plain")
    assert "filename*=UTF-8''r%C3%A9sum%C3%A9%20notes.txt" in r.headers["content-disposition"]
    assert env.client.get(f"{DOCS}/{doc['id']}/download", headers=B).status_code == 404


# ---------------- re-ingest ----------------
def test_reingest_rules(env):
    doc = upload(env).json()                                    # queued
    r = env.client.post(f"{DOCS}/{doc['id']}/ingest", headers=A)
    assert r.status_code == 409 and err(r)["code"] == "ingestion_in_progress"
    env.col.docs[0]["status"] = "failed"
    assert env.client.post(f"{DOCS}/{doc['id']}/ingest", headers=A).status_code == 202
    env.col.docs[0]["status"] = "failed"
    env.ingestion.fail = True
    r = env.client.post(f"{DOCS}/{doc['id']}/ingest", headers=A)
    assert r.status_code == 502 and env.col.docs[0]["status"] == "failed"   # unchanged on failure


# ---------------- delete ----------------
def test_delete_removes_vectors_file_and_record(env):
    doc = upload(env).json()
    r = env.client.delete(f"{DOCS}/{doc['id']}", headers=A)
    assert r.status_code == 204
    assert env.embedding.deleted == [doc["id"]] and env.storage.objects == {} and env.col.docs == []
    assert env.client.get(f"{DOCS}/{doc['id']}", headers=A).status_code == 404
    assert env.client.delete(f"{DOCS}/{doc['id']}", headers=A).status_code == 404


def test_delete_other_users_document_is_404(env):
    doc = upload(env).json()
    assert env.client.delete(f"{DOCS}/{doc['id']}", headers=B).status_code == 404
    assert len(env.col.docs) == 1


def test_delete_is_retryable_when_vector_removal_fails(env):
    doc = upload(env).json()
    env.embedding.fail = True
    r = env.client.delete(f"{DOCS}/{doc['id']}", headers=A)
    assert r.status_code == 502
    assert env.client.get(f"{DOCS}/{doc['id']}", headers=A).status_code == 404       # hidden while deleting
    assert env.client.get(DOCS, headers=A).json()["total"] == 0
    assert len(env.storage.objects) == 1                                              # file kept until vectors are gone
    env.embedding.fail = False
    assert env.client.delete(f"{DOCS}/{doc['id']}", headers=A).status_code == 204
    assert env.storage.objects == {} and env.col.docs == []


# ---------------- internal status callback ----------------
def test_internal_status_requires_key(env):
    doc = upload(env).json()
    url = f"/internal/v1/documents/{doc['id']}/status"
    assert env.client.patch(url, json={"status": "processing"}).status_code == 401
    assert env.client.patch(url, json={"status": "processing"}, headers={"X-Internal-Key": "wrong"}).status_code == 401


def test_internal_status_lifecycle(env):
    doc = upload(env).json()
    url = f"/internal/v1/documents/{doc['id']}/status"
    assert env.client.patch(url, headers=INTERNAL, json={"status": "processing"}).json()["status"] == "processing"
    assert env.client.patch(url, headers=INTERNAL, json={"status": "ready", "chunk_count": 12, "page_count": 3}).status_code == 200
    j = env.client.get(f"{DOCS}/{doc['id']}", headers=A).json()
    assert j["status"] == "ready" and j["chunk_count"] == 12 and j["page_count"] == 3 and j["ready_at"]
    env.client.patch(url, headers=INTERNAL, json={"status": "failed", "detail": "no text"})
    j = env.client.get(f"{DOCS}/{doc['id']}", headers=A).json()
    assert j["status"] == "failed" and j["status_detail"] == "no text"


def test_internal_status_gone_and_deleting(env):
    assert env.client.patch("/internal/v1/documents/nope/status", headers=INTERNAL, json={"status": "ready"}).status_code == 404
    doc = upload(env).json()
    env.col.docs[0]["status"] = "deleting"
    r = env.client.patch(f"/internal/v1/documents/{doc['id']}/status", headers=INTERNAL, json={"status": "ready"})
    assert r.status_code == 409 and err(r)["code"] == "document_deleting"
    assert env.client.patch(f"/internal/v1/documents/{doc['id']}/status", headers=INTERNAL, json={"status": "deleting"}).status_code == 422


def test_ingestion_progress_is_not_overwritten_by_late_queued_transition(env):
    """Upload marks 'queued' only from uploaded/failed/ready, so a fast ingestion result survives."""
    import asyncio
    doc = upload(env).json()
    env.col.docs[0]["status"] = "ready"
    from app.routers.documents import start_ingestion
    result = asyncio.run(start_ingestion(dict(env.col.docs[0]), env.repo, env.ingestion, raise_on_failure=False))
    assert result["status"] == "queued"          # ready -> queued is the intended re-index path
    env.col.docs[0]["status"] = "processing"
    result = asyncio.run(start_ingestion(dict(env.col.docs[0]), env.repo, env.ingestion, raise_on_failure=False))
    assert result["status"] == "processing"      # but a running job is never rewound


# ---------------- health ----------------
def test_health_ready_and_db_outage(env):
    assert env.client.get("/health").json()["status"] == "ok"
    r = env.client.get("/ready")
    assert r.status_code == 200 and r.json()["checks"] == {"mongo": True, "object_storage": True}
    env.storage.ok = False
    env.mongo.ok = False
    r = env.client.get("/ready")
    assert r.status_code == 503 and r.json()["checks"] == {"mongo": False, "object_storage": False}
    assert env.client.get("/metrics").status_code == 200
    assert env.client.get("/openapi.json").status_code == 200


# ---------------- internal conversation scope validation ----------------
def test_validate_scope_requires_owned_ready_documents(env):
    from app.repository import utcnow
    for doc_id, owner, status in (("d1", "user-a", "ready"), ("d2", "user-b", "ready"), ("d3", "user-a", "processing")):
        env.col.docs.append({"_id": doc_id, "owner_id": owner, "status": status, "created_at": utcnow()})
    key = {"X-Internal-Key": "dev-internal-key-change-me"}
    ok = env.client.post("/internal/v1/documents/validate-scope", headers=key,
                         json={"owner_id": "user-a", "document_ids": ["d1", "d1"]})
    assert ok.status_code == 200 and ok.json()["document_ids"] == ["d1"]
    cross_owner = env.client.post("/internal/v1/documents/validate-scope", headers=key,
                                  json={"owner_id": "user-a", "document_ids": ["d2"]})
    assert cross_owner.status_code == 404
    not_ready = env.client.post("/internal/v1/documents/validate-scope", headers=key,
                                json={"owner_id": "user-a", "document_ids": ["d3"]})
    assert not_ready.status_code == 409

def test_validate_empty_scope_is_allowed_without_granting_access(env):
    key = {"X-Internal-Key": "dev-internal-key-change-me"}
    response = env.client.post("/internal/v1/documents/validate-scope", headers=key,
                               json={"owner_id": "user-a", "document_ids": []})
    assert response.status_code == 200 and response.json()["document_ids"] == []
