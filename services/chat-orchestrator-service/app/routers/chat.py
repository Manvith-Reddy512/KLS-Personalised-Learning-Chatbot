import json
import logging
import uuid
from dataclasses import dataclass
from typing import Optional

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.clients import LLMClient
from app.config import ChatSettings
from app.dependencies import get_cfg, get_current_user, get_documents, get_llm, get_rag, get_repo
from app.rag import NO_ANSWER, Prepared, RagPipeline, extract_citations, make_title
from app.routing import classify_query
from app.repository import ChatRepository, utcnow
from app.clients import DocumentClient
from app.schemas import AssistantMessage, ChatRequest, ChatResponse
from shared.common.errors import AppError

logger = logging.getLogger("chat")
router = APIRouter(prefix="/api/v1/chat", tags=["chat"])


@dataclass
class Turn:
    conversation_id: str
    is_new: bool
    started_at: object
    prepared: Prepared
    selected_document_ids: list[str]

    @property
    def sources(self) -> list[dict]:
        return self.prepared.build["sources"]

    @property
    def grounded(self) -> bool:
        return bool(self.prepared.build["grounded"])

    @property
    def messages(self) -> list[dict]:
        return self.prepared.build["messages"]

    @property
    def response_mode(self) -> str:
        return self.prepared.response_mode

    @property
    def should_generate(self) -> bool:
        return self.response_mode == "direct" or self.grounded


async def _prepare(body: ChatRequest, user: dict, repo: ChatRepository, rag: RagPipeline, cfg: ChatSettings,
                   documents: DocumentClient) -> Turn:
    """Everything before generation. Nothing is stored yet, so a failure leaves no half-finished conversation."""
    started = utcnow()
    is_new = body.conversation_id is None
    conv_id = body.conversation_id or str(uuid.uuid4())
    history: list[dict] = []
    if is_new:
        requested_scope = list(dict.fromkeys(body.document_ids or []))
        selected_document_ids = await documents.validate_scope(user["id"], requested_scope)
    else:
        conversation = await repo.get_conversation(conv_id, user["id"])  # other users' ids look like missing ones
        if conversation is None:
            raise AppError(404, "conversation_not_found", "Conversation not found")
        selected_document_ids = list(conversation.get("selected_document_ids") or [])
        # Scope changes must go through PATCH /conversations/{id}/scope, never an individual chat turn.
        requested_scope = list(dict.fromkeys(body.document_ids or [])) if body.document_ids is not None else None
        if requested_scope is not None and set(requested_scope) != set(selected_document_ids):
            raise AppError(409, "conversation_scope_mismatch",
                           "This conversation has a saved document scope. Update it through the conversation scope endpoint.")
        # Only reuse turns created under this exact saved document scope. This prevents a prior
        # answer grounded in a previously selected file from being smuggled into the new scope.
        stored = await repo.recent_messages(conv_id, user["id"], max(cfg.history_messages * 4, cfg.history_messages))
        scoped_history = [m for m in stored if m.get("selected_document_ids") == selected_document_ids]
        history = [{"role": m["role"], "content": m["content"]}
                   for m in scoped_history[-cfg.history_messages:]] if cfg.history_messages else []
        # Direct LLM turns do not depend on document-service. Before RAG, re-check ownership/readiness
        # so deleted, failed, or stale documents cannot remain usable through an old conversation record.
        if classify_query(body.message, history) == "rag":
            selected_document_ids = await documents.validate_scope(user["id"], selected_document_ids)
    prepared = await rag.prepare(user, body.message, history, selected_document_ids, body.top_k)
    return Turn(conv_id, is_new, started, prepared, selected_document_ids)


async def _persist(turn: Turn, body: ChatRequest, user: dict, repo: ChatRepository, answer: str,
                   model: Optional[str]) -> tuple[str, str, list[int], object]:
    now = utcnow()
    if turn.is_new:
        await repo.create_conversation({"_id": turn.conversation_id, "owner_id": user["id"],
                                        "title": make_title(body.message), "created_at": turn.started_at,
                                        "updated_at": now, "message_count": 0,
                                        "selected_document_ids": turn.selected_document_ids})
    citations = extract_citations(answer, turn.sources)
    user_id, assistant_id = str(uuid.uuid4()), str(uuid.uuid4())
    base = {"conversation_id": turn.conversation_id, "owner_id": user["id"]}
    await repo.add_exchange(
        turn.conversation_id, user["id"],
        {**base, "_id": user_id, "role": "user", "content": body.message,
         "selected_document_ids": turn.selected_document_ids, "created_at": turn.started_at},
        {**base, "_id": assistant_id, "role": "assistant", "content": answer,
         "selected_document_ids": turn.selected_document_ids, "sources": turn.sources,
         "citations": citations, "grounded": turn.grounded, "response_mode": turn.response_mode,
         "query_used": turn.prepared.query_used, "model": model, "created_at": now},
    )
    logger.info("Conversation %s: answered (grounded=%s, sources=%d, citations=%s)", turn.conversation_id,
                turn.grounded, len(turn.sources), citations)
    return user_id, assistant_id, citations, now


@router.post("/messages", response_model=ChatResponse, summary="Ask the educational assistant",
             description="Routes general questions directly to the LLM and document-specific questions through RAG. "
                         "RAG answers may include source citations; direct answers do not use document retrieval.")
async def send_message(body: ChatRequest, user: dict = Depends(get_current_user), repo: ChatRepository = Depends(get_repo),
                       rag: RagPipeline = Depends(get_rag), llm: LLMClient = Depends(get_llm),
                       cfg: ChatSettings = Depends(get_cfg), documents: DocumentClient = Depends(get_documents)):
    turn = await _prepare(body, user, repo, rag, cfg, documents)
    model: Optional[str] = None
    usage: Optional[dict] = None
    if turn.should_generate:
        result = await llm.generate(turn.messages, cfg.answer_temperature, cfg.answer_max_tokens)
        answer, model, usage = result["content"].strip(), result.get("model"), result.get("usage")
        if not answer:
            raise AppError(502, "empty_answer", "The model returned an empty answer; please try again")
    else:
        answer = NO_ANSWER
    user_id, assistant_id, citations, now = await _persist(turn, body, user, repo, answer, model)
    return ChatResponse(
        conversation_id=turn.conversation_id, user_message_id=user_id,
        message=AssistantMessage(id=assistant_id, content=answer, sources=turn.sources, citations=citations,
                                 grounded=turn.grounded, response_mode=turn.response_mode, created_at=now),
        query_used=turn.prepared.query_used, model=model, usage=usage)


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload)}\n\n"


@router.post("/stream", summary="Stream an educational assistant response as Server-Sent Events",
             description="General questions use the direct LLM path; document-specific questions use RAG. Events "
                         "(`data: {json}`): `meta` (conversation_id, sources, grounded, response_mode, query_used) → many "
                         "`token` ({text}) → `done` (message_id, citations) or `error` ({error: {code, message}}). "
                         "Retrieval/authentication errors and LLM start-up errors are normal HTTP errors, sent before "
                         "the stream begins. The exchange is stored only when the stream completes.")
async def stream_message(body: ChatRequest, user: dict = Depends(get_current_user), repo: ChatRepository = Depends(get_repo),
                         rag: RagPipeline = Depends(get_rag), llm: LLMClient = Depends(get_llm),
                         cfg: ChatSettings = Depends(get_cfg), documents: DocumentClient = Depends(get_documents)):
    turn = await _prepare(body, user, repo, rag, cfg, documents)
    it = None
    first: Optional[str] = None
    if turn.should_generate:
        it = llm.stream(turn.messages, cfg.answer_temperature, cfg.answer_max_tokens).__aiter__()
        try:
            first = await it.__anext__()
        except StopAsyncIteration:
            first = None
        except BaseException:
            await it.aclose()
            raise

    async def events():
        parts: list[str] = []
        try:
            yield _sse({"type": "meta", "conversation_id": turn.conversation_id, "sources": turn.sources,
                        "grounded": turn.grounded, "response_mode": turn.response_mode,
                        "query_used": turn.prepared.query_used})
            if it is None:
                parts.append(NO_ANSWER)
                yield _sse({"type": "token", "text": NO_ANSWER})
            else:
                if first is not None:
                    parts.append(first)
                    yield _sse({"type": "token", "text": first})
                async for piece in it:
                    parts.append(piece)
                    yield _sse({"type": "token", "text": piece})
            answer = "".join(parts).strip()
            if not answer:
                raise AppError(502, "empty_answer", "The model returned an empty answer; please try again")
            _, assistant_id, citations, _ = await _persist(turn, body, user, repo, answer,
                                                           None)
            yield _sse({"type": "done", "message_id": assistant_id, "conversation_id": turn.conversation_id,
                        "citations": citations})
        except AppError as exc:
            yield _sse({"type": "error", "error": {"code": exc.code, "message": exc.message}})
        except Exception:
            logger.exception("Streaming chat failed")
            yield _sse({"type": "error", "error": {"code": "internal_error", "message": "Streaming failed"}})
        finally:
            if it is not None:
                await it.aclose()

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
