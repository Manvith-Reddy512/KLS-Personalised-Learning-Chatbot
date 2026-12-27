# Chat Orchestrator Service

The chat orchestrator routes general educational questions directly to the LLM and document-specific questions through the RAG pipeline.

## Query routing

Routing is deterministic and rule-based; it does not make an extra LLM or embedding call.

- **Direct LLM:** greetings, general explanations, and conceptual questions without an explicit reference to learning materials. The orchestrator builds a tutor prompt using the learner's preferences and recent conversation history, then calls the existing LLM service. Retrieval and context building are skipped.
- **RAG:** questions that refer to documents, uploaded files, PDFs, notes, slides, handouts, textbook chapters, pages, or requests to summarize/extract/generate material from those sources. The existing rewrite → retrieval → context-builder → LLM flow is preserved.
- **Follow-ups:** a short follow-up inherits RAG only when the latest user message explicitly referenced learning material. Other follow-ups default to direct LLM.

The response includes `message.response_mode` (`direct` or `rag`). `grounded` remains `true` only for answers based on retrieved passages; direct answers have `grounded: false` and no document sources/citations. The frontend uses `response_mode` to avoid showing the “no matching document passage” notice for direct answers.

## API

| Method | Path | Description |
|---|---|---|
| POST | `/api/v1/chat/messages` | Non-streaming assistant response |
| POST | `/api/v1/chat/stream` | Same routing and generation, streamed as SSE |

For RAG answers, citation markers such as `[1]` refer to `sources[].id`. Direct answers do not use document retrieval or citations.

## Configuration

Existing retrieval, context, rewrite, and answer settings remain unchanged. The router introduces no new service, model, or configuration dependency.

## Tests

Run from the repository root:

```bash
pytest services/chat-orchestrator-service/tests
```

The tests cover direct and RAG routing, streaming, follow-up routing, and preservation of the existing RAG flow.


## Conversation document isolation

Each conversation stores `selected_document_ids` as its server-side allow-list. New conversations accept an initial `document_ids` list; subsequent turns use the saved list and reject attempts to override it in a message request. Change an existing conversation's scope explicitly with `PATCH /api/v1/conversations/{id}/scope` and `{ "selected_document_ids": [...] }`. The document service validates that every selected document belongs to the authenticated owner and is ready. Empty scope means **no document access** (LLM-only), never "all documents".

The retrieval service also fails closed for an empty allow-list and always combines the document filter with the owner filter in Qdrant. Conversation history sent to the model is restricted to turns created under the current exact document scope, so changing a conversation's scope does not carry previous document-grounded answers into the new prompt. Legacy conversations without a saved scope are treated as empty scope.

## Personalisation engine

`app/personalization.py` turns explicit user-service preferences into deterministic system-prompt instructions for both direct LLM and RAG answers. It uses learning style, difficulty, explanation style, answer length, preferred language, subjects of interest, learning goals, and daily study time. The learner can edit these at `/preferences` (backed by `/api/v1/users/me/preferences`). The engine does not infer sensitive traits or silently profile message contents.
