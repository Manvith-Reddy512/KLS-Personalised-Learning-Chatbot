from fastapi import APIRouter, Depends, Query, Response

from app.dependencies import get_current_user, get_documents, get_repo
from app.repository import ChatRepository
from app.schemas import ConversationDetail, ConversationList, ConversationOut, ConversationScopeUpdate, MessageOut
from app.clients import DocumentClient
from shared.common.errors import AppError

router = APIRouter(prefix="/api/v1/conversations", tags=["conversations"])


def _conv(doc: dict) -> ConversationOut:
    return ConversationOut(id=doc["_id"], title=doc["title"],
                           selected_document_ids=doc.get("selected_document_ids", []), created_at=doc["created_at"],
                           updated_at=doc["updated_at"], message_count=doc.get("message_count", 0))


def _msg(doc: dict) -> MessageOut:
    return MessageOut(id=doc["_id"], seq=doc["seq"], role=doc["role"], content=doc["content"],
                      sources=doc.get("sources", []), citations=doc.get("citations", []), grounded=doc.get("grounded"),
                      response_mode=doc.get("response_mode", "rag"), created_at=doc["created_at"])


@router.get("", response_model=ConversationList, summary="My conversations (most recently active first)")
async def list_conversations(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
                             user: dict = Depends(get_current_user), repo: ChatRepository = Depends(get_repo)):
    items, total = await repo.list_conversations(user["id"], limit, offset)
    return ConversationList(items=[_conv(c) for c in items], total=total, limit=limit, offset=offset)


@router.get("/{conv_id}", response_model=ConversationDetail, summary="A conversation with its messages and sources")
async def get_conversation(conv_id: str, limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                           user: dict = Depends(get_current_user), repo: ChatRepository = Depends(get_repo)):
    conv = await repo.get_conversation(conv_id, user["id"])
    if conv is None:
        raise AppError(404, "conversation_not_found", "Conversation not found")
    messages = await repo.list_messages(conv_id, user["id"], limit, offset)
    return ConversationDetail(conversation=_conv(conv), messages=[_msg(m) for m in messages], limit=limit, offset=offset)


@router.patch("/{conv_id}/scope", response_model=ConversationOut, summary="Update the documents available to a conversation")
async def update_conversation_scope(conv_id: str, body: ConversationScopeUpdate,
                                    user: dict = Depends(get_current_user),
                                    repo: ChatRepository = Depends(get_repo),
                                    documents: DocumentClient = Depends(get_documents)):
    # Check conversation ownership first; then validate every document before changing scope.
    if await repo.get_conversation(conv_id, user["id"]) is None:
        raise AppError(404, "conversation_not_found", "Conversation not found")
    selected = await documents.validate_scope(user["id"], list(dict.fromkeys(body.selected_document_ids)))
    updated = await repo.update_document_scope(conv_id, user["id"], selected)
    if updated is None:
        raise AppError(404, "conversation_not_found", "Conversation not found")
    return _conv(updated)


@router.delete("/{conv_id}", status_code=204, summary="Delete a conversation and its messages")
async def delete_conversation(conv_id: str, user: dict = Depends(get_current_user), repo: ChatRepository = Depends(get_repo)):
    if not await repo.delete_conversation(conv_id, user["id"]):
        raise AppError(404, "conversation_not_found", "Conversation not found")
    return Response(status_code=204)
